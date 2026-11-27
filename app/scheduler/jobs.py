"""Tareas periódicas del bot."""

import logging
from datetime import UTC, datetime, timedelta

from telegram import Bot
from telegram.ext import CallbackContext, JobQueue

from app.config import settings
from app.database import SessionLocal
from app.models.user import User
from app.repositories.event_repository import get_unlogged_missed_tasks
from app.repositories.expense_repository import get_expenses_between
from app.repositories.task_repository import get_all_pending_tasks, get_todays_tasks
from app.services import event_log
from app.services.expense_service import current_week_bounds, format_weekly_expenses
from app.services.reminder_service import (
    next_notification_at,
    send_task_reminder,
)
from app.services.task_service import format_todays_tasks
from app.services.weather_service import WeatherError, format_day, get_forecast

logger = logging.getLogger(__name__)
TASK_JOB_PREFIX = "reminder:"
_RUNNING_TASK_IDS: set[int] = set()


def task_job_name(task_id: int) -> str:
    return f"{TASK_JOB_PREFIX}{task_id}"


def cancel_task_job(job_queue: JobQueue, task_id: int) -> None:
    """Elimina cualquier ejecucion pendiente de una tarea."""
    for job in job_queue.get_jobs_by_name(task_job_name(task_id)):
        job.schedule_removal()


def schedule_task_job(job_queue: JobQueue, task_id: int, when: datetime | None) -> None:
    """Programa una tarea una sola vez, reemplazando su job anterior.

    `misfire_grace_time=None` = ejecuta aunque el job se registre tarde. Una tarea
    vencida se programa para `max(due_at, now)`, o sea el instante de la consulta;
    el viaje de ida y vuelta a Neon tarda más que el margen por defecto de 1 s de
    APScheduler y el aviso se descartaba como `missed`, cada hora, para siempre.
    """
    cancel_task_job(job_queue, task_id)
    if when is None:
        return
    job_queue.run_once(
        send_scheduled_reminder,
        when=when,
        data={"task_id": task_id},
        name=task_job_name(task_id),
        job_kwargs={"misfire_grace_time": None},
    )


async def send_scheduled_reminder(context: CallbackContext) -> None:
    """Ejecuta un aviso y encadena su proxima insistencia, si corresponde."""
    task_id = int(context.job.data["task_id"])
    if task_id in _RUNNING_TASK_IDS:
        return
    _RUNNING_TASK_IDS.add(task_id)
    try:
        try:
            next_at = await send_task_reminder(context.bot, task_id)
        except Exception as e:
            logger.error("Error en recordatorio programado task_id=%s: %s", task_id, e)
            next_at = datetime.now(UTC) + timedelta(
                minutes=settings.reminder_reconciliation_minutes
            )
    finally:
        _RUNNING_TASK_IDS.discard(task_id)
    schedule_task_job(context.job_queue, task_id, next_at)


def reconcile_reminder_jobs(job_queue: JobQueue) -> int:
    """Reconstruye todos los jobs desde PostgreSQL despues de un reinicio."""
    db = SessionLocal()
    try:
        now = datetime.now(UTC)
        schedules = [
            (task.id, next_notification_at(task, now)) for task in get_all_pending_tasks(db)
        ]
    finally:
        db.close()

    for job in job_queue.jobs():
        if job.name and job.name.startswith(TASK_JOB_PREFIX):
            job.schedule_removal()
    for task_id, when in schedules:
        schedule_task_job(job_queue, task_id, when)

    scheduled = sum(when is not None for _, when in schedules)
    logger.info("Scheduler reconciliado: %s recordatorios programados", scheduled)
    return scheduled


async def reconcile_reminders(context: CallbackContext) -> None:
    """Respaldo horario: repara jobs perdidos y registra avisos ignorados."""
    try:
        reconcile_reminder_jobs(context.job_queue)
    except Exception as e:
        logger.error("Error reconciliando recordatorios: %s", e)
        return
    await check_missed_reminders(context.bot)


async def check_missed_reminders(bot: Bot) -> None:
    """Marca como 'missed' los recordatorios notificados que el usuario ignoró.

    Solo registra el evento analítico (base de las métricas de adherencia);
    no reenvía nada. La tarea sigue visible en /pendientes.
    """
    cutoff = datetime.now(UTC) - timedelta(hours=settings.reminder_missed_after_hours)
    db = SessionLocal()
    try:
        for task in get_unlogged_missed_tasks(db, cutoff):
            event_log.emit(
                db,
                "reminder_missed",
                task.user_id,
                task_id=task.id,
                due_at=task.due_at.isoformat(),
                notified_at=task.last_notified_at.isoformat(),
            )
            logger.info("event=reminder_missed task_id=%s", task.id)
    except Exception as e:
        logger.error(f"Error en check_missed_reminders: {e}")
    finally:
        db.close()


async def send_weekly_expense_summaries(bot: Bot) -> None:
    """Envía resumen semanal de gastos a usuarios con gastos registrados."""
    db = SessionLocal()
    try:
        users = db.query(User).all()
        for user in users:
            # Un usuario que falla (ej. bloqueó el bot) no debe impedir
            # que el resto reciba su resumen.
            try:
                start_at, end_at = current_week_bounds(user.timezone)
                expenses = get_expenses_between(
                    db=db,
                    user_id=user.id,
                    start_at=start_at,
                    end_at=end_at,
                )
                if not expenses:
                    continue

                text = format_weekly_expenses(expenses)
                await bot.send_message(chat_id=user.telegram_chat_id, text=text)
            except Exception as e:
                logger.error(f"Error enviando resumen semanal a user {user.id}: {e}")
    except Exception as e:
        logger.error(f"Error en send_weekly_expense_summaries: {e}")
    finally:
        db.close()


def _user_forecast_today_tomorrow(user: User):
    """(hoy, mañana) para el usuario, o (None, None) si no tiene ciudad o falla."""
    if user.weather_lat is None or user.weather_lon is None:
        return None, None
    try:
        return get_forecast(user.weather_lat, user.weather_lon, user.timezone)
    except WeatherError as e:
        logger.warning("event=briefing_weather_failed user_id=%s detail=%s", user.id, e)
        return None, None


async def send_morning_briefing(bot: Bot) -> None:
    """Resumen matinal: clima de hoy + tareas del día.

    Solo se envía si hay algo que decir (clima o tareas). Un usuario que falla no
    impide al resto recibir el suyo (mismo patrón que el resumen semanal).
    """
    db = SessionLocal()
    try:
        for user in db.query(User).all():
            try:
                today, _ = _user_forecast_today_tomorrow(user)
                tasks = get_todays_tasks(db=db, user_id=user.id, user_tz=user.timezone)

                if today is None and not tasks:
                    continue  # nada que aportar y sin ciudad configurada

                parts = ["☀️ Buenos días"]
                if today is not None:
                    parts.append(f"\nHoy en {user.weather_city}:\n{format_day(today)}")
                parts.append("\n" + format_todays_tasks(tasks, user.timezone))
                await bot.send_message(chat_id=user.telegram_chat_id, text="\n".join(parts))
            except Exception as e:
                logger.error(f"Error enviando resumen matinal a user {user.id}: {e}")
    except Exception as e:
        logger.error(f"Error en send_morning_briefing: {e}")
    finally:
        db.close()


async def send_night_briefing(bot: Bot) -> None:
    """Resumen nocturno: cómo estará el clima mañana (solo si hay ciudad)."""
    db = SessionLocal()
    try:
        for user in db.query(User).all():
            try:
                _, tomorrow = _user_forecast_today_tomorrow(user)
                if tomorrow is None:
                    continue
                text = (
                    f"🌙 Mañana en {user.weather_city}:\n{format_day(tomorrow)}\n\nQue descanses."
                )
                await bot.send_message(chat_id=user.telegram_chat_id, text=text)
            except Exception as e:
                logger.error(f"Error enviando resumen nocturno a user {user.id}: {e}")
    except Exception as e:
        logger.error(f"Error en send_night_briefing: {e}")
    finally:
        db.close()

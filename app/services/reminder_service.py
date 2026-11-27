"""Envío de recordatorios por Telegram y actualización de estado."""

import logging
from datetime import UTC, datetime, timedelta

from telegram import Bot

from app.bot.keyboards import reminder_keyboard
from app.config import settings
from app.database import SessionLocal
from app.models.task import Task, TaskStatus
from app.repositories.task_repository import get_task_by_id, record_reminder_sent

logger = logging.getLogger(__name__)


def _as_utc(value: datetime) -> datetime:
    """Normaliza datetimes; SQLite de tests puede devolverlos sin tzinfo."""
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def next_notification_at(task: Task, now: datetime | None = None) -> datetime | None:
    """Proximo acceso necesario para una tarea, o None si agoto sus avisos."""
    now = _as_utc(now or datetime.now(UTC))
    max_total_notifications = settings.reminder_max_renotifications + 1
    if task.status != TaskStatus.pending or task.notify_count >= max_total_notifications:
        return None

    due_at = _as_utc(task.due_at)
    if task.last_notified_at is None or _as_utc(task.last_notified_at) < due_at:
        target = due_at
    else:
        target = _as_utc(task.last_notified_at) + timedelta(
            minutes=settings.reminder_renotify_minutes
        )
    return max(target, now)


async def send_task_reminder(bot: Bot, task_id: int) -> datetime | None:
    """Envia un aviso puntual y devuelve cuando debe ejecutarse de nuevo."""
    db = SessionLocal()
    try:
        task = get_task_by_id(db, task_id)
        if task is None:
            return None

        now = datetime.now(UTC)
        target = next_notification_at(task, now)
        if target is None or target > now:
            return target

        if not await _send_reminder(bot, db, task):
            return now + timedelta(minutes=settings.reminder_reconciliation_minutes)
        return next_notification_at(task, datetime.now(UTC))
    finally:
        db.close()


def _get_due_tasks(db, now: datetime) -> list[Task]:
    """Tareas pendientes vencidas que toca notificar ahora (primer aviso o insistencia).

    Insistencia: si el usuario no responde, se reenvía cada `reminder_renotify_minutes`
    hasta `reminder_max_renotifications` reenvíos (notify_count cuenta el primer aviso
    como 1), luego se detiene. La tarea sigue visible en /pendientes.
    """
    from sqlalchemy import or_

    renotify_before = now - timedelta(minutes=settings.reminder_renotify_minutes)
    # notify_count incluye el primer aviso, así que el tope total es max+1 envíos.
    max_total_notifications = settings.reminder_max_renotifications + 1

    return (
        db.query(Task)
        .filter(
            Task.status == TaskStatus.pending,
            Task.due_at <= now,
            Task.notify_count < max_total_notifications,
            or_(
                # Nunca notificada, o la última notificación fue antes del due_at
                # vigente (ocurre tras posponer: debe reenviarse a la nueva hora)...
                Task.last_notified_at.is_(None),
                Task.last_notified_at < Task.due_at,
                # ...o ya pasó el intervalo de insistencia desde el último aviso.
                Task.last_notified_at <= renotify_before,
            ),
        )
        .all()
    )


def _reminder_text(task: Task, time_str: str) -> str:
    """Texto del recordatorio. Varía en los reenvíos para no parecer repetido.

    task.notify_count aquí es el número de avisos previos (0 = primer aviso).
    """
    is_resend = task.notify_count > 0
    # ¿Es el último reenvío permitido? (notify_count llegará al tope con este envío)
    is_last = task.notify_count + 1 >= settings.reminder_max_renotifications + 1

    if not is_resend:
        return f"🔔 Recordatorio\n\n📝 {task.title}\n🕒 {time_str}\n\n¿Qué deseas hacer?"

    header = "⏰ Sigue pendiente" + (" (último aviso)" if is_last else "")
    text = f"{header}\n\n📝 {task.title}\n🕒 {time_str}\n\n¿Qué deseas hacer?"
    if is_last:
        text += "\n\nNo te insistiré más; quedará en /pendientes."
    return text


async def close_reminder_message(bot: Bot, chat_id: int, message_id: int | None) -> None:
    """Deja sin acciones un aviso anterior: lo borra o, si no puede, le quita los botones.

    Best-effort: un mensaje viejo que no se pudo cerrar nunca debe romper el flujo.
    Telegram no deja borrar mensajes de más de 48 horas; ahí queda el fallback.
    """
    if not message_id:
        return
    try:
        await bot.delete_message(chat_id=chat_id, message_id=message_id)
        return
    except Exception as e:
        logger.info("event=reminder_message_delete_failed message_id=%s detail=%s", message_id, e)
    try:
        await bot.edit_message_reply_markup(
            chat_id=chat_id, message_id=message_id, reply_markup=None
        )
    except Exception as e:
        logger.warning(
            "event=reminder_message_close_failed message_id=%s detail=%s", message_id, e
        )


async def _send_reminder(bot: Bot, db, task: Task) -> bool:
    from zoneinfo import ZoneInfo

    from app.models.user import User

    user = db.query(User).filter(User.id == task.user_id).first()
    if not user:
        return False

    tz = ZoneInfo(user.timezone)
    due_local = task.due_at.astimezone(tz)
    time_str = due_local.strftime("%H:%M")

    # Sin parse_mode: el título lo escribe el usuario y un '*' o '_' suelto
    # haría que Telegram rechace el mensaje.
    text = _reminder_text(task, time_str)

    previous_message_id = task.last_reminder_message_id
    try:
        # Primero el aviso nuevo: si Telegram falla, el usuario conserva el anterior.
        sent = await bot.send_message(
            chat_id=user.telegram_chat_id,
            text=text,
            reply_markup=reminder_keyboard(task.id),
        )
    except Exception as e:
        # Si falla el envío no rompemos el proceso — se reintentará
        logger.error(f"Error enviando recordatorio tarea {task.id}: {e}")
        return False

    # Registrar el envío: evita duplicados, cuenta para la insistencia y deja
    # este mensaje como el único vigente de la tarea.
    record_reminder_sent(db, task, getattr(sent, "message_id", None))
    from app.services import event_log

    event_log.emit(
        db, "reminder_sent", task.user_id, task_id=task.id, notify_count=task.notify_count
    )
    if previous_message_id and previous_message_id != task.last_reminder_message_id:
        await close_reminder_message(bot, user.telegram_chat_id, previous_message_id)
    return True

import asyncio
import contextlib
import logging
from datetime import timedelta
from zoneinfo import ZoneInfo

from telegram import Update
from telegram.error import NetworkError, TelegramError, TimedOut
from telegram.ext import ContextTypes

from app.bot.access import restricted
from app.config import settings
from app.database import SessionLocal
from app.models.task import TaskStatus
from app.repositories.task_repository import (
    clear_reminder_message,
    get_or_create_user,
    get_task_by_id,
    get_user_by_id,
    postpone_task,
    update_task_status,
)
from app.scheduler.jobs import cancel_task_job, schedule_task_job
from app.services import event_log, rate_limiter, task_service
from app.services.expense_service import format_expenses_confirmation, register_expenses_from_text
from app.services.llm_client import LLMError, transcribe_audio
from app.services.reminder_service import close_reminder_message
from app.services.task_service import process_message

logger = logging.getLogger(__name__)

RATE_LIMIT_REPLY = (
    "🙏 Vas muy rápido. Espera un momento antes de enviarme otro mensaje "
    "(esto protege la cuota gratuita del modelo)."
)

# Telegram devolvió Bad Gateway y Timed out en ráfaga el 26/08/2026 y un audio se
# perdió sin respuesta. Solo se reintenta la descarga (idempotente y sin costo);
# Whisper se llama una única vez, ya con los bytes en mano.
VOICE_DOWNLOAD_RETRIES = 2
VOICE_DOWNLOAD_RETRY_WAIT_S = 1.5

VOICE_DOWNLOAD_FAILED_REPLY = (
    "No pude descargar el audio por un problema de conexión. Inténtalo nuevamente."
)


def _process_text(db, user, text: str) -> task_service.MessageResult:
    """Pipeline compartido de texto libre (mensajes escritos y audios transcritos).

    Regex de gastos primero (cero tokens). Solo gana si pudo leer el gasto
    completo; si detectó intención pero no el monto (ej. "8 lucas"), cede al
    LLM, que entiende modismos chilenos.
    """
    expenses, _ = register_expenses_from_text(db=db, user=user, text=text)
    if expenses:
        for expense in expenses:
            event_log.emit(
                db,
                "expense_created",
                user.id,
                expense_id=expense.id,
                amount=expense.amount,
                category=expense.category,
                source="regex",
            )
        return task_service.MessageResult(reply=format_expenses_confirmation(expenses))
    return process_message(db=db, user=user, text=text)


@restricted
async def message_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Interpreta mensajes libres como gastos o recordatorios."""
    tg_user = update.effective_user
    text = update.message.text

    if not rate_limiter.allow(tg_user.id):
        await update.message.reply_text(RATE_LIMIT_REPLY)
        return

    db = SessionLocal()
    try:
        user, _ = get_or_create_user(
            db=db,
            telegram_user_id=tg_user.id,
            telegram_chat_id=update.effective_chat.id,
            first_name=tg_user.first_name,
            username=tg_user.username,
        )
        result = _process_text(db, user, text)
        if result.task is not None:
            schedule_task_job(context.job_queue, result.task.id, result.task.due_at)
        reply = result.reply
    finally:
        db.close()

    await update.message.reply_text(reply)


def _record_voice_received(tg_user, chat_id: int, duration_s: int | None) -> None:
    """Deja constancia del audio apenas llega, antes de cualquier I/O que falle.

    Sesión propia y corta: descargar y transcribir puede tardar decenas de
    segundos y no vale la pena retener una conexión a Neon mientras tanto. Como
    todo el event log, es instrumentación: nunca puede tumbar el flujo del audio.
    """
    db = None
    try:
        db = SessionLocal()
        user, _ = get_or_create_user(
            db=db,
            telegram_user_id=tg_user.id,
            telegram_chat_id=chat_id,
            first_name=tg_user.first_name,
            username=tg_user.username,
        )
        event_log.emit(db, "voice_received", user.id, duration_s=duration_s)
    except Exception:
        logger.warning("event=voice_received_log_failed user_id=%s", tg_user.id)
    finally:
        if db is not None:
            db.close()


async def _download_voice(voice, user_id: int) -> bytes | None:
    """Baja el audio desde Telegram. None si la red no lo permitió.

    `get_file()` y `download_as_bytearray()` son las dos llamadas que fallaban sin
    respuesta para el usuario: sus NetworkError llegaban al error_handler global.
    Tope fijo de reintentos, nunca un bucle indefinido.
    """
    for attempt in range(1, VOICE_DOWNLOAD_RETRIES + 2):
        try:
            tg_file = await voice.get_file()
            return bytes(await tg_file.download_as_bytearray())
        except (NetworkError, TimedOut) as e:
            logger.warning(
                "event=voice_download_error user_id=%s attempt=%d detail=%s",
                user_id,
                attempt,
                type(e).__name__,
            )
            if attempt > VOICE_DOWNLOAD_RETRIES:
                return None
            await asyncio.sleep(VOICE_DOWNLOAD_RETRY_WAIT_S)


@restricted
async def voice_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Transcribe un mensaje de voz con Whisper y lo procesa como texto.

    Tres etapas separadas, cada una con su propio fallo y su propia respuesta:
    descarga desde Telegram, transcripción en Whisper y procesamiento del texto.
    """
    tg_user = update.effective_user
    voice = update.message.voice

    logger.info(
        "event=voice_received user_id=%s duration_s=%s", tg_user.id, voice.duration
    )
    _record_voice_received(tg_user, update.effective_chat.id, voice.duration)

    if voice.duration and voice.duration > settings.voice_max_duration_seconds:
        await update.message.reply_text(
            f"El audio es muy largo (máx. {settings.voice_max_duration_seconds} segundos)."
        )
        return

    if not rate_limiter.allow(tg_user.id):
        await update.message.reply_text(RATE_LIMIT_REPLY)
        return

    # 1) Descarga desde Telegram
    audio = await _download_voice(voice, tg_user.id)
    if audio is None:
        logger.warning("event=voice_download_failed user_id=%s", tg_user.id)
        # La misma red que tumbó la descarga puede tumbar esta respuesta: es lo
        # último que se intenta, y si tampoco sale, el audio ya quedó registrado.
        with contextlib.suppress(TelegramError):
            await update.message.reply_text(VOICE_DOWNLOAD_FAILED_REPLY)
        return
    logger.info("event=voice_downloaded user_id=%s bytes=%d", tg_user.id, len(audio))

    # 2) Transcripción — en un hilo: transcribe_audio usa httpx síncrono y hasta
    # 30 s bloqueando el event loop dejarían al bot sin atender nada más.
    try:
        text = await asyncio.to_thread(transcribe_audio, audio)
    except LLMError as e:
        logger.warning(
            "event=voice_transcription_failed user_id=%s status=%s", tg_user.id, e.status
        )
        await update.message.reply_text(
            "No pude transcribir el audio en este momento. Inténtalo de nuevo o escríbeme."
        )
        return

    if not text:
        logger.info("event=voice_empty_transcription user_id=%s", tg_user.id)
        await update.message.reply_text("No escuché nada en el audio. ¿Puedes repetirlo?")
        return

    logger.info("event=voice_transcribed user_id=%s text_len=%d", tg_user.id, len(text))

    # 3) Procesamiento del texto (misma ruta que un mensaje escrito)
    db = SessionLocal()
    try:
        user, _ = get_or_create_user(
            db=db,
            telegram_user_id=tg_user.id,
            telegram_chat_id=update.effective_chat.id,
            first_name=tg_user.first_name,
            username=tg_user.username,
        )
        event_log.emit(
            db,
            "voice_transcribed",
            user.id,
            duration_s=voice.duration,
            text_len=len(text),
        )
        result = _process_text(db, user, text)
        if result.task is not None:
            schedule_task_job(context.job_queue, result.task.id, result.task.due_at)
        reply = result.reply
    finally:
        db.close()

    await update.message.reply_text(f'🎤 Escuché: "{text}"\n\n{reply}')


# Estados en español para mostrar al usuario
_STATUS_ES = {
    TaskStatus.pending: "pendiente",
    TaskStatus.completed: "completada",
    TaskStatus.cancelled: "cancelada",
}


def _handle_postpone(db, task, postpone_arg: str | None, job_queue=None) -> str:
    """Pospone una tarea. arg = "tomorrow" o minutos (de los configurados).

    postpone_task reinicia notify_count, así que la nueva hora vuelve a tener su
    ciclo de insistencia. Se valida el arg para no aceptar callbacks arbitrarios.
    """
    if postpone_arg == "tomorrow":
        new_due = task.due_at + timedelta(days=1)
        by = "1d"
    else:
        try:
            minutes = int(postpone_arg)
        except (TypeError, ValueError):
            return "No reconocí esa opción para posponer."
        if minutes not in settings.postpone_options_minutes:
            return "Esa opción para posponer ya no está disponible."
        new_due = task.due_at + timedelta(minutes=minutes)
        by = f"{minutes}m"

    postpone_task(db, task, new_due)
    if job_queue is not None:
        schedule_task_job(job_queue, task.id, new_due)
    event_log.emit(db, "reminder_postponed", task.user_id, task_id=task.id, by=by)

    user = get_user_by_id(db, task.user_id)
    tz = ZoneInfo(user.timezone if user else "America/Santiago")
    new_due_local = new_due.astimezone(tz)
    if postpone_arg == "tomorrow":
        return f"📅 {task.title} — pospuesta para mañana a las {new_due_local.strftime('%H:%M')}."
    return f"⏰ {task.title} — te aviso de nuevo a las {new_due_local.strftime('%H:%M')}."


@restricted
async def button_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Maneja los botones inline de los recordatorios.

    Sin parse_mode: los títulos los escribe el usuario y un '*' o '_' suelto
    haría que Telegram rechace el mensaje.
    """
    query = update.callback_query
    await query.answer()

    # Callbacks: "complete:<id>", "cancel:<id>", "postpone:<min>:<id>",
    # "postpone:tomorrow:<id>". Posponer trae un argumento extra en medio.
    parts = query.data.split(":")
    action = parts[0]
    postpone_arg = parts[1] if action == "postpone" else None
    task_id = int(parts[-1])

    db = SessionLocal()
    # Aviso vigente que quedó abierto en otro mensaje (callback antiguo).
    stale_message_id = None
    try:
        task = get_task_by_id(db, task_id)
        if not task:
            response = "No encontré esa tarea."

        elif task.status != TaskStatus.pending:
            cancel_task_job(context.job_queue, task.id)
            status_es = _STATUS_ES.get(task.status, task.status.value)
            response = f"Esta tarea ya fue marcada como {status_es}."

        elif action == "complete":
            if task.recurrence in task_service.VALID_RECURRENCES:
                # Recurrente: no se completa la serie, avanza a la siguiente ocurrencia.
                user = get_user_by_id(db, task.user_id)
                user_tz = user.timezone if user else "America/Santiago"
                new_due = task_service.next_occurrence(task.due_at, task.recurrence, user_tz)
                postpone_task(db, task, new_due)
                schedule_task_job(context.job_queue, task.id, new_due)
                event_log.emit(
                    db,
                    "recurring_advanced",
                    task.user_id,
                    task_id=task.id,
                    next_due=new_due.isoformat(),
                )
                due_local = new_due.astimezone(ZoneInfo(user_tz))
                response = (
                    f"✅ {task.title} — listo por esta vez.\n"
                    f"🔁 Próximo recordatorio: {due_local.strftime('%d/%m a las %H:%M')}"
                )
            else:
                update_task_status(db, task, TaskStatus.completed)
                cancel_task_job(context.job_queue, task.id)
                event_log.emit(db, "reminder_completed", task.user_id, task_id=task.id)
                response = f"✅ {task.title} — marcada como completada."
            stale_message_id = clear_reminder_message(db, task)

        elif action == "cancel":
            update_task_status(db, task, TaskStatus.cancelled)
            cancel_task_job(context.job_queue, task.id)
            event_log.emit(
                db,
                "reminder_cancelled",
                task.user_id,
                task_id=task.id,
                was_recurring=task.recurrence is not None,
            )
            if task.recurrence in task_service.VALID_RECURRENCES:
                response = f"🗑️ {task.title} — cancelada. No se repetirá más."
            else:
                response = f"🗑️ {task.title} — cancelada."
            stale_message_id = clear_reminder_message(db, task)

        elif action == "postpone":
            due_before = task.due_at
            response = _handle_postpone(db, task, postpone_arg, context.job_queue)
            if task.due_at != due_before:  # solo si el posponer fue válido
                stale_message_id = clear_reminder_message(db, task)

        else:
            response = "Acción no reconocida."
    finally:
        db.close()

    # El mensaje que el usuario tocó queda sin botones con el edit de abajo. Si el
    # aviso vigente era otro (tocó un callback antiguo), se cierra también.
    message = query.message
    if stale_message_id and message is not None and stale_message_id != message.message_id:
        await close_reminder_message(context.bot, message.chat_id, stale_message_id)

    await query.edit_message_text(response)

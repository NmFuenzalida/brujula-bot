import logging
from datetime import time
from zoneinfo import ZoneInfo

from telegram import BotCommand
from telegram.error import Conflict, NetworkError
from telegram.ext import (
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    MessageHandler,
    filters,
)

from app.bot.commands import (
    ciudad,
    comandos,
    gasto,
    gastos_semana,
    hoy,
    pendientes,
    start,
    uso,
)
from app.bot.handlers import button_callback, message_handler, voice_handler
from app.config import settings
from app.scheduler.jobs import (
    reconcile_reminder_jobs,
    reconcile_reminders,
    send_morning_briefing,
    send_night_briefing,
    send_weekly_expense_summaries,
)

# Menú nativo de Telegram (el botón "/"). Mejora la descubribilidad sin que el
# usuario tenga que escribir /comandos.
BOT_COMMANDS = [
    BotCommand("comandos", "Ver todo lo que puedo hacer"),
    BotCommand("hoy", "Tareas de hoy"),
    BotCommand("pendientes", "Ver y cancelar tus tareas"),
    BotCommand("gasto", "Registrar un gasto (/gasto 5000 café)"),
    BotCommand("gastos_semana", "Resumen de gastos de la semana"),
    BotCommand("ciudad", "Fijar tu ciudad para el clima"),
    BotCommand("uso", "Estado de recursos y cuota"),
]


async def _post_init(app) -> None:
    await app.bot.set_my_commands(BOT_COMMANDS)
    try:
        reconcile_reminder_jobs(app.job_queue)
    except Exception:
        logger.exception("No se pudieron cargar los recordatorios al iniciar")


logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
# httpx incluye la URL completa de Telegram (y el token del bot) en logs INFO.
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)


async def error_handler(update, context) -> None:
    if isinstance(context.error, Conflict):
        logger.warning(
            "Conflicto de instancias detectado (409). Solo debe correr una instancia del bot."
        )
    elif isinstance(context.error, NetworkError):
        logger.warning("Error de red transitorio: %s", context.error)
    else:
        logger.exception("Error inesperado: %s", context.error)


def main() -> None:
    app = ApplicationBuilder().token(settings.telegram_bot_token).post_init(_post_init).build()
    app.add_error_handler(error_handler)

    # Comandos
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("comandos", comandos))
    app.add_handler(CommandHandler("pendientes", pendientes))
    app.add_handler(CommandHandler("hoy", hoy))
    app.add_handler(CommandHandler("gasto", gasto))
    app.add_handler(CommandHandler("gastos_semana", gastos_semana))
    app.add_handler(CommandHandler("ciudad", ciudad))
    app.add_handler(CommandHandler("uso", uso))

    # Mensajes de texto libres
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, message_handler))

    # Mensajes de voz (Whisper de Groq)
    app.add_handler(MessageHandler(filters.VOICE, voice_handler))

    # Botones inline
    app.add_handler(CallbackQueryHandler(button_callback))

    job_queue = app.job_queue
    # Los recordatorios exactos se cargan en _post_init. Esta reconciliacion
    # horaria recupera jobs perdidos y registra recordatorios ignorados.
    job_queue.run_repeating(
        callback=reconcile_reminders,
        interval=settings.reminder_reconciliation_minutes * 60,
        first=min(settings.reminder_reconciliation_minutes * 60, 300),
        name="reminder_reconciliation",
    )
    # En PTB v20+, days usa 0-6 = domingo-sábado: (0,) = domingo 20:00,
    # cerrando la semana (lunes-domingo) que resume current_week_bounds.
    job_queue.run_daily(
        callback=lambda ctx: send_weekly_expense_summaries(ctx.bot),
        time=time(hour=20, minute=0, tzinfo=ZoneInfo(settings.default_timezone)),
        days=(0,),
        name="weekly_expense_summaries",
    )
    # Resumen matinal: clima de hoy + tareas del día.
    job_queue.run_daily(
        callback=lambda ctx: send_morning_briefing(ctx.bot),
        time=time(
            hour=settings.morning_briefing_hour,
            minute=0,
            tzinfo=ZoneInfo(settings.default_timezone),
        ),
        name="morning_briefing",
    )
    # Resumen nocturno: cómo estará el clima mañana.
    job_queue.run_daily(
        callback=lambda ctx: send_night_briefing(ctx.bot),
        time=time(
            hour=settings.night_briefing_hour, minute=0, tzinfo=ZoneInfo(settings.default_timezone)
        ),
        name="night_briefing",
    )

    logger.info("Brújula Bot iniciado. Presiona Ctrl+C para detener.")
    app.run_polling()


if __name__ == "__main__":
    main()

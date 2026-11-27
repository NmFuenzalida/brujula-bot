import logging

from telegram import Update
from telegram.ext import ContextTypes

from app.bot.access import restricted
from app.bot.keyboards import pending_tasks_keyboard
from app.config import settings
from app.database import SessionLocal
from app.repositories.stats_repository import get_database_size_bytes, get_row_counts
from app.repositories.task_repository import get_or_create_user, get_pending_tasks, get_todays_tasks
from app.services.expense_service import (
    format_expense_confirmation,
    format_weekly_expenses,
    get_current_week_expenses,
    register_expense,
)
from app.services.neon_usage_service import NeonUsageError, get_project_compute_hours
from app.services.task_service import format_pending_tasks, format_todays_tasks
from app.services.usage_tracker import get_today_stats
from app.services.weather_service import WeatherError, geocode

logger = logging.getLogger(__name__)

WELCOME_NEW = """👋 ¡Hola, {name}! Soy Brújula Bot.

Puedo ayudarte a recordar lo que necesites. Escríbeme en lenguaje natural (o mándame un audio 🎤):

• "Recuérdame comprar café mañana a las 18:00"
• "Recuérdame llamar al doctor el 21 de junio a las 10"
• "Recuérdame pagar el estacionamiento todos los meses el 5 a las 10"
• "Gasté 8 lucas en sushi"
• "¿Qué tengo para mañana?"

Si ignoras un recordatorio te insistiré un par de veces para que no se te pase.

Escribe /comandos para ver todo lo que puedo hacer.
"""

WELCOME_BACK = "👋 ¡Hola de nuevo, {name}! ¿En qué te puedo ayudar hoy?\n\nEscribe /comandos si quieres recordar lo que puedo hacer."

COMANDOS = """🧭 Comandos de Brújula Bot

Recordatorios (escríbelos en lenguaje natural o por audio 🎤):
• "Recuérdame sacar la basura mañana a las 20:00"
• "Recuérdame llamar al doctor el 21 de junio a las 10" — fechas con día y mes
• "Recuérdame pagar la luz todos los meses el 5 a las 10" — recurrente mensual 🔁
• También: "todos los días", "cada semana", "todos los lunes"

Cuando te llegue un recordatorio puedes tocar:
✅ Completar · 🗑️ Cancelar · ⏰ posponer (15 min / 1 h / 3 h) · 📅 Mañana
Si no respondes, te insisto cada tanto y luego queda en /pendientes.

Gastos:
• "Gasté 8 lucas en sushi" o /gasto 5000 café
• /gastos_semana — resumen de la semana

Consultas y listas:
/hoy — tareas de hoy
/pendientes — ver tus tareas y cancelarlas con 🗑️
• "¿qué tengo mañana?", "¿cuánto he gastado?"

Clima:
/ciudad <lugar> — fija tu ciudad (ej. /ciudad Valparaíso)
Cada mañana te mando el clima del día + tus tareas, y en la noche el clima de mañana.

Otros:
/uso — estado de la base de datos y cuota del modelo
/comandos — esta lista
"""


@restricted
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    tg_user = update.effective_user
    db = SessionLocal()
    try:
        user, created = get_or_create_user(
            db=db,
            telegram_user_id=tg_user.id,
            telegram_chat_id=update.effective_chat.id,
            first_name=tg_user.first_name,
            username=tg_user.username,
        )
    finally:
        db.close()

    if created:
        text = WELCOME_NEW.format(name=tg_user.first_name)
    else:
        text = WELCOME_BACK.format(name=tg_user.first_name)

    await update.message.reply_text(text)


@restricted
async def comandos(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Lista completa de lo que el bot sabe hacer."""
    await update.message.reply_text(COMANDOS)


@restricted
async def ciudad(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Fija la ciudad del usuario para el clima. Geocodifica con Open-Meteo."""
    tg_user = update.effective_user
    query = " ".join(context.args).strip()
    if not query:
        await update.message.reply_text(
            "Dime tu ciudad así: /ciudad Valparaíso\n"
            "La uso para el clima de la mañana y de la noche."
        )
        return

    try:
        place = geocode(query)
    except WeatherError:
        await update.message.reply_text(
            "No pude consultar el servicio de ubicación en este momento. Inténtalo de nuevo."
        )
        return

    if place is None:
        await update.message.reply_text(
            f'No encontré "{query}". Prueba con el nombre de la ciudad, por ejemplo: /ciudad Santiago.'
        )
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
        user.weather_lat = place.lat
        user.weather_lon = place.lon
        user.weather_city = place.name
        db.commit()
    finally:
        db.close()

    await update.message.reply_text(
        f"📍 Listo. Tu clima será para {place.name}.\n"
        "Cada mañana te mando el clima del día + tus tareas, y en la noche el de mañana."
    )


@restricted
async def pendientes(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    tg_user = update.effective_user
    db = SessionLocal()
    try:
        user, _ = get_or_create_user(
            db=db,
            telegram_user_id=tg_user.id,
            telegram_chat_id=update.effective_chat.id,
            first_name=tg_user.first_name,
            username=tg_user.username,
        )
        tasks = get_pending_tasks(db=db, user_id=user.id)
        user_tz = user.timezone
        text = format_pending_tasks(tasks, user_tz)
        keyboard = pending_tasks_keyboard(tasks)
    finally:
        db.close()

    if keyboard:
        text += "\n\nToca 🗑️ para cancelar una tarea."
    await update.message.reply_text(text, reply_markup=keyboard)


@restricted
async def hoy(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    tg_user = update.effective_user
    db = SessionLocal()
    try:
        user, _ = get_or_create_user(
            db=db,
            telegram_user_id=tg_user.id,
            telegram_chat_id=update.effective_chat.id,
            first_name=tg_user.first_name,
            username=tg_user.username,
        )
        user_tz = user.timezone
        tasks = get_todays_tasks(db=db, user_id=user.id, user_tz=user_tz)
        text = format_todays_tasks(tasks, user_tz)
    finally:
        db.close()

    await update.message.reply_text(text)


@restricted
async def gasto(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    tg_user = update.effective_user
    db = SessionLocal()
    try:
        user, _ = get_or_create_user(
            db=db,
            telegram_user_id=tg_user.id,
            telegram_chat_id=update.effective_chat.id,
            first_name=tg_user.first_name,
            username=tg_user.username,
        )
        expense, error = register_expense(db=db, user=user, args=context.args)
        text = error if error else format_expense_confirmation(expense)
    finally:
        db.close()

    await update.message.reply_text(text)


def _miles(n: int) -> str:
    """Separador de miles chileno: 100000 -> 100.000"""
    return f"{n:,}".replace(",", ".")


def _bar(used: float, limit: float, width: int = 10) -> str:
    """Barra de progreso simple: ▓▓▓░░░░░░░ 30%"""
    pct = min(used / limit, 1.0) if limit > 0 else 0.0
    filled = round(pct * width)
    return "▓" * filled + "░" * (width - filled) + f" {pct:.0%}"


@restricted
async def uso(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Estado de la DB (free tier de Neon) y consumo del free tier de Groq."""
    db = SessionLocal()
    try:
        size_bytes = get_database_size_bytes(db)
        counts = get_row_counts(db)
        database_available = True
    except Exception as e:
        logger.warning("No se pudo consultar PostgreSQL para /uso: %s", e)
        size_bytes = 0
        counts = {"users": 0, "tasks": 0, "expenses": 0}
        database_available = False
    finally:
        db.close()

    size_mb = size_bytes / (1024 * 1024)
    stats = get_today_stats()

    if database_available:
        storage_text = (
            f"💾 Base de datos (Neon, free tier {settings.neon_storage_limit_mb} MB)\n"
            f"{_bar(size_mb, settings.neon_storage_limit_mb)}\n"
            f"Usado: {size_mb:.1f} MB · usuarios: {counts['users']} · "
            f"tareas: {counts['tasks']} · gastos: {counts['expenses']}\n\n"
        )
    else:
        storage_text = "💾 Base de datos: conexión no disponible\n\n"

    if settings.neon_api_key and settings.neon_project_id:
        try:
            compute_hours = get_project_compute_hours(
                settings.neon_api_key, settings.neon_project_id
            )
            compute_text = (
                f"⚙️ Cómputo Neon ({settings.neon_compute_limit_cu_hours} CU-hours/mes)\n"
                f"{_bar(compute_hours, settings.neon_compute_limit_cu_hours)}\n"
                f"Usado: {compute_hours:.1f} CU-hours\n\n"
            )
        except NeonUsageError as e:
            logger.warning("No se pudo consultar consumo Neon: %s", e)
            compute_text = "⚙️ Cómputo Neon: consulta temporalmente no disponible\n\n"
    else:
        compute_text = "⚙️ Cómputo Neon: configura NEON_API_KEY y NEON_PROJECT_ID\n\n"

    text = (
        "📊 Estado de recursos\n\n"
        f"{compute_text}"
        f"{storage_text}"
        f"🧠 LLM Groq ({settings.groq_model})\n"
        f"Llamadas hoy: {stats['llm_requests']} / ~{settings.groq_daily_request_limit}\n"
        f"{_bar(stats['llm_requests'], settings.groq_daily_request_limit)}\n"
        f"Tokens hoy: {_miles(stats['llm_tokens'])} / ~{_miles(settings.groq_daily_token_limit)}\n"
        f"{_bar(stats['llm_tokens'], settings.groq_daily_token_limit)}\n"
        "\n"
        f"🎤 Whisper ({settings.groq_whisper_model})\n"
        f"Audios hoy: {stats['whisper_requests']} / ~{settings.whisper_daily_request_limit}\n"
        "\n"
        "Los contadores de Groq son aproximados: se llevan localmente y se "
        "reinician con cada día y cada reinicio del bot."
    )
    await update.message.reply_text(text)


@restricted
async def gastos_semana(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    tg_user = update.effective_user
    db = SessionLocal()
    try:
        user, _ = get_or_create_user(
            db=db,
            telegram_user_id=tg_user.id,
            telegram_chat_id=update.effective_chat.id,
            first_name=tg_user.first_name,
            username=tg_user.username,
        )
        expenses = get_current_week_expenses(db=db, user=user)
        text = format_weekly_expenses(expenses)
    finally:
        db.close()

    await update.message.reply_text(text)

"""Control de acceso por whitelist de telegram_user_id.

ALLOWED_USER_IDS vacío = bot abierto (modo desarrollo / uso personal).
Con IDs configurados, cualquier otro usuario recibe un mensaje de bot privado
SIN consumir tokens del LLM ni tocar la base de datos.
"""

import logging
from functools import wraps

from telegram import Update
from telegram.ext import ContextTypes

from app.config import settings

logger = logging.getLogger(__name__)

PRIVATE_BOT_MESSAGE = (
    "🔒 Este bot es privado.\n\n"
    "Tu ID de Telegram es {user_id}. Si deberías tener acceso, "
    "envíale ese número al administrador."
)


def allowed_ids() -> set[int]:
    """IDs permitidos desde settings ('111, 222' -> {111, 222}). Vacío = todos."""
    raw = settings.allowed_user_ids or ""
    ids = set()
    for part in raw.split(","):
        part = part.strip()
        if part.isdigit():
            ids.add(int(part))
    return ids


def is_allowed(telegram_user_id: int | None) -> bool:
    ids = allowed_ids()
    if not ids:
        return True  # whitelist vacía = bot abierto
    return telegram_user_id in ids


def restricted(handler):
    """Decorador para handlers de PTB: corta el flujo si el usuario no está permitido."""

    @wraps(handler)
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE):
        user = update.effective_user
        user_id = user.id if user else None
        if not is_allowed(user_id):
            logger.info("event=access_denied user_id=%s", user_id)
            if update.callback_query:
                await update.callback_query.answer("🔒 Bot privado.", show_alert=True)
            elif update.message:
                await update.message.reply_text(PRIVATE_BOT_MESSAGE.format(user_id=user_id))
            return None
        return await handler(update, context)

    return wrapper

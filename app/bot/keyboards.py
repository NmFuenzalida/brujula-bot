from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from app.config import settings

# Telegram limita el largo visible de los botones; truncamos títulos largos.
_MAX_BUTTON_TITLE = 28
# Máximo de botones de cancelación para no exceder el límite de filas de Telegram.
MAX_CANCEL_BUTTONS = 10


def _format_minutes(minutes: int) -> str:
    """Minutos -> etiqueta corta legible: 15 -> '15 min', 60 -> '1 h', 180 -> '3 h'."""
    if minutes % 60 == 0:
        return f"{minutes // 60} h"
    if minutes > 60:
        h, m = divmod(minutes, 60)
        return f"{h} h {m} min"
    return f"{minutes} min"


def pending_tasks_keyboard(tasks) -> InlineKeyboardMarkup | None:
    """Un botón 🗑️ por tarea pendiente para cancelarla. None si no hay tareas."""
    if not tasks:
        return None
    rows = []
    for i, task in enumerate(tasks[:MAX_CANCEL_BUTTONS], 1):
        title = task.title if len(task.title) <= _MAX_BUTTON_TITLE else task.title[: _MAX_BUTTON_TITLE - 1] + "…"
        rows.append(
            [InlineKeyboardButton(f"🗑️ {i}. {title}", callback_data=f"cancel:{task.id}")]
        )
    return InlineKeyboardMarkup(rows)


def reminder_keyboard(task_id: int) -> InlineKeyboardMarkup:
    """Teclado inline para acciones sobre un recordatorio.

    Los botones de posponer salen de settings.postpone_options_minutes (configurable);
    el callback es genérico (postpone:<min>:<id> y postpone:tomorrow:<id>) para no
    añadir código por cada opción.
    """
    rows = [
        [
            InlineKeyboardButton("✅ Completar", callback_data=f"complete:{task_id}"),
            InlineKeyboardButton("🗑️ Cancelar", callback_data=f"cancel:{task_id}"),
        ]
    ]

    # Botones de posponer (máx 2 por fila para que se lean bien), más "Mañana".
    snooze_buttons = [
        InlineKeyboardButton(
            f"⏰ {_format_minutes(m)}", callback_data=f"postpone:{m}:{task_id}"
        )
        for m in settings.postpone_options_minutes
    ]
    snooze_buttons.append(
        InlineKeyboardButton("📅 Mañana", callback_data=f"postpone:tomorrow:{task_id}")
    )
    for i in range(0, len(snooze_buttons), 2):
        rows.append(snooze_buttons[i : i + 2])

    return InlineKeyboardMarkup(rows)

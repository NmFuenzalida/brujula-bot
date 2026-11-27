"""Lógica de negocio para crear y consultar tareas.

El LLM propone (parser_llm). El backend valida y ejecuta (aquí).
"""

import calendar
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.config import settings
from app.models.task import Task
from app.models.user import User
from app.repositories import expense_repository, task_repository
from app.schemas.parsed_intent import ParsedIntent
from app.services import event_log, google_calendar, parser_service, pending_store
from app.services.expense_service import format_expense_confirmation
from app.services.llm_client import LLMError
from app.services.parser_llm import parse_message
from app.services.parser_service import resolve_datetime

logger = logging.getLogger(__name__)

MAX_MESSAGE_LEN = 500

# Se ofrece junto a cada pregunta por la hora: el usuario puede zafar con una
# respuesta corta ("hoy") en vez de inventar un horario.
TIME_OPTIONS_HINT = 'Puedes responder "hoy", "mañana" o una hora exacta como "18:30".'

LLM_FALLBACK = (
    "No pude interpretar tu solicitud en este momento. "
    'Prueba con una fecha explícita, por ejemplo: "mañana a las 18:00".'
)

# Menú de capacidades — se muestra cuando el bot no entiende (intent=unknown).
CAPABILITIES_MENU = (
    "No entendí tu solicitud o no es algo que pueda hacer todavía. Esto es lo que sí puedo:\n\n"
    "📝 Crear recordatorios — \"recuérdame pagar la luz mañana a las 19:00\"\n"
    "📅 Con fecha y mes — \"recuérdame el 21 de junio a las 10 llamar al doctor\"\n"
    "🔁 Recordatorios recurrentes — \"págame el estacionamiento todos los meses el 5 a las 10\"\n"
    "💸 Registrar gastos — \"gasté 8 lucas en sushi\"\n"
    "❓ Consultas — \"¿qué tengo mañana?\", \"¿cuánto he gastado?\"\n"
    "🎤 Mensajes de voz — mándame un audio\n"
    "📋 Ver y cancelar pendientes — /pendientes\n"
    "📊 Resumen de gastos — /gastos_semana\n"
    "☀️ Clima — fija tu ciudad con /ciudad\n\n"
    "Escribe /comandos para la lista completa. ¿Qué necesitas?"
)


@dataclass
class MessageResult:
    """Resultado de procesar un mensaje. El handler solo formatea y responde."""

    reply: str
    task: Task | None = None  # presente solo si se creó un recordatorio


def process_message(db: Session, user: User, text: str) -> MessageResult:
    """Flujo conversacional completo para recordatorios.

    1) ¿Hay aclaración pendiente? -> interpretar como continuación o cancelación.
    2) Si no, clasificar intención con el LLM.
    3) Resolver fecha de forma determinística, validar y crear / pedir aclaración.
    """
    text = (text or "").strip()
    if len(text) > MAX_MESSAGE_LEN:
        return MessageResult(reply="Ese mensaje es demasiado largo. Resume tu recordatorio.")

    logger.info("event=message_received user_id=%s len=%d", user.telegram_user_id, len(text))

    pending = pending_store.get_pending(user.telegram_user_id)
    if pending:
        return _handle_continuation(db, user, text, pending)

    try:
        intent = parse_message(text)
    except LLMError as e:
        logger.warning("event=llm_error user_id=%s status=%s", user.telegram_user_id, e.status)
        event_log.emit(db, "llm_error", user.id, status=e.status)
        # Un 429 o una caída de Groq no debería obligar a repetir un recordatorio
        # simple que el backend puede resolver por sí solo.
        return _repair_llm_failure(db, user, text) or MessageResult(reply=LLM_FALLBACK)

    logger.info(
        "event=intent_detected user_id=%s intent=%s needs_clarification=%s",
        user.telegram_user_id,
        intent.intent,
        intent.needs_clarification,
    )
    event_log.emit(
        db,
        "intent_detected",
        user.id,
        intent=intent.intent,
        needs_clarification=intent.needs_clarification,
        text_len=len(text),
    )

    if intent.intent == "cancel":
        return MessageResult(
            reply=(
                "No hay ninguna acción pendiente para cancelar.\n"
                "Para cancelar un recordatorio ya creado, usa /pendientes y toca 🗑️ junto a la tarea."
            )
        )

    if intent.intent == "chitchat":
        return MessageResult(
            reply=(
                "¡Hola! Soy Brújula, tu asistente. "
                'Escríbeme algo como "Recuérdame pagar la luz mañana a las 19:00" '
                'o "gasté 8 lucas en sushi".'
            )
        )

    if intent.intent == "unknown":
        return _repair_unknown(db, user, text) or MessageResult(reply=CAPABILITIES_MENU)

    if intent.intent == "create_calendar_event":
        return _handle_calendar_event(db, user, intent)

    if intent.intent == "create_expense":
        return _handle_expense(db, user, intent)

    if intent.intent == "list_tasks":
        return _handle_list_tasks(db, user, intent)

    if intent.intent == "query_expenses":
        return _handle_query_expenses(db, user)

    # intent == create_reminder
    task_title = (intent.task or "").strip()
    if not task_title:
        return MessageResult(reply="¿Qué quieres que te recuerde?")

    recurrence = intent.recurrence if intent.recurrence in VALID_RECURRENCES else None
    datetime_text = (intent.datetime_text or "").strip()
    due_at = resolve_datetime(datetime_text, user.timezone) if datetime_text else None

    # "hoy", "mañana", "cuando puedas": sin hora exacta pero con intención clara.
    flexible_time = False
    if due_at is None and datetime_text:
        due_at = parser_service.resolve_flexible_datetime(datetime_text, user.timezone)
        flexible_time = due_at is not None

    if due_at is None:
        # El LLM reconoció el recordatorio pero perdió la expresión temporal
        # ("en 2 minuto"). El mensaje original sí la trae: se resuelve con el mismo
        # parser determinístico, sin una segunda llamada al LLM.
        repaired = _repair_as_reminder(db, user, text, "llm_temporal_repaired", recurrence)
        if repaired is not None:
            return repaired
        # Falta la hora de verdad. Si el usuario ya dio una fecha ("próximo lunes"),
        # se conserva para combinarla con la hora que responda después.
        pending_store.set_pending(
            user.telegram_user_id, task_title, date_text=datetime_text or None, recurrence=recurrence
        )
        logger.info("event=clarification_requested user_id=%s missing=scheduled_at", user.telegram_user_id)
        event_log.emit(
            db, "clarification_requested", user.id, has_date_text=bool(datetime_text)
        )
        when = f" {datetime_text}" if datetime_text else ""
        question = (
            intent.clarification_question
            or f"Entendí que quieres que te recuerde {task_title}{when}.\n¿A qué hora quieres que te avise?"
        )
        # Se pregunta una sola vez, y siempre ofreciendo salidas cortas.
        return MessageResult(reply=f"{question}\n{TIME_OPTIONS_HINT}")

    return _create_and_confirm(
        db, user, task_title, due_at, recurrence=recurrence, flexible_time=flexible_time
    )


def _repair_unknown(db: Session, user: User, text: str) -> MessageResult | None:
    """Reparación determinística cuando el LLM devuelve unknown (cero tokens extra).

    Si el mensaje trae una fecha/hora que el parser resuelve solo, se crea el
    recordatorio con el título limpio. Conservador: descarta preguntas
    informativas y textos que quedan sin título después de limpiar la fecha.
    """
    return _repair_as_reminder(db, user, text, event_type="unknown_repaired")


def _repair_llm_failure(db: Session, user: User, text: str) -> MessageResult | None:
    """Rescata un recordatorio simple cuando Groq falla o limita la llamada."""
    return _repair_as_reminder(db, user, text, event_type="llm_fallback_repaired")


def _repair_as_reminder(
    db: Session, user: User, text: str, event_type: str, recurrence: str | None = None
) -> MessageResult | None:
    """Crea una tarea solo si el texto trae hora resoluble y no es una pregunta."""
    if parser_service.looks_like_question(text):
        return None
    due_at = resolve_datetime(text, user.timezone)
    if due_at is None:
        return None
    title = parser_service.extract_title(text)
    if not title:
        return None
    logger.info("event=%s user_id=%s", event_type, user.telegram_user_id)
    event_log.emit(db, event_type, user.id)
    return _create_and_confirm(db, user, title, due_at, recurrence=recurrence)


def _handle_continuation(db: Session, user: User, text: str, pending) -> MessageResult:
    """El usuario responde a una aclaración pendiente."""
    if _is_cancellation(text):
        pending_store.clear_pending(user.telegram_user_id)
        logger.info("event=pending_cancelled user_id=%s", user.telegram_user_id)
        event_log.emit(db, "pending_cancelled", user.id)
        return MessageResult(reply="Entendido. Cancelé la creación del recordatorio.")

    due_at, flexible_time = _resolve_answer(text, user.timezone, pending.date_text)
    if due_at is None:
        return MessageResult(
            reply=f'No entendí la hora. {TIME_OPTIONS_HINT} Escribe "cancelar" para descartar.'
        )

    pending_store.clear_pending(user.telegram_user_id)
    logger.info("event=pending_completed user_id=%s", user.telegram_user_id)
    return _create_and_confirm(
        db,
        user,
        pending.task,
        due_at,
        recurrence=getattr(pending, "recurrence", None),
        flexible_time=flexible_time,
    )


def _resolve_answer(
    text: str, user_tz: str, date_text: str | None
) -> tuple[datetime | None, bool]:
    """Interpreta la respuesta a "¿a qué hora?". Devuelve (due_at, hora_flexible)."""
    # Si quedó una fecha pendiente ("próximo lunes") y el usuario responde solo la
    # hora ("10 am"), se combinan. Si no, se interpreta la respuesta completa.
    if date_text:
        bare_time = parser_service.match_bare_time(text)
        if bare_time is not None:
            hour, minute = bare_time
            combined = resolve_datetime(f"{date_text} a las {hour}:{minute:02d}", user_tz)
            if combined is not None:
                return combined, False

    due_at = resolve_datetime(text, user_tz)
    if due_at is not None:
        return due_at, False

    flexible = parser_service.resolve_flexible_datetime(text, user_tz)
    if flexible is None:
        return None, False
    # "cuando puedas" sobre una fecha ya dada mueve la hora, no el día.
    if date_text and not parser_service.has_day_word(text):
        on_pending_date = resolve_datetime(
            f"{date_text} a las {settings.flexible_reminder_hour}:00", user_tz
        )
        if on_pending_date is not None:
            return on_pending_date, True
    return flexible, True


def _create_and_confirm(
    db: Session,
    user: User,
    title: str,
    due_at: datetime,
    recurrence: str | None = None,
    flexible_time: bool = False,
) -> MessageResult:
    """Validación final del backend y creación de la tarea."""
    if due_at <= datetime.now(UTC):
        return MessageResult(reply="Esa hora ya pasó. Indícame una hora futura.")

    task = task_repository.create_task(
        db=db, user_id=user.id, title=title, due_at=due_at, recurrence=recurrence
    )
    logger.info(
        "event=reminder_created user_id=%s reminder_id=%s scheduled_at=%s recurrence=%s",
        user.telegram_user_id,
        task.id,
        due_at.isoformat(),
        recurrence,
    )
    event_log.emit(
        db,
        "reminder_created",
        user.id,
        task_id=task.id,
        scheduled_at=due_at.isoformat(),
        recurrence=recurrence,
    )
    confirmation = format_task_confirmation(task, user.timezone)
    if flexible_time:
        # La hora la eligió el backend: hay que decirlo, nunca aplicarla en silencio.
        local = due_at.astimezone(ZoneInfo(user.timezone))
        confirmation += (
            f"\n\nNo me diste una hora exacta, así que lo dejé a las "
            f"{local.strftime('%H:%M')}. Dime otra hora si prefieres."
        )
    return MessageResult(reply=confirmation, task=task)


# --- Google Calendar ---


def _handle_calendar_event(db: Session, user: User, intent: ParsedIntent) -> MessageResult:
    """Agenda en Google Calendar y programa el aviso previo por Telegram.

    Calendar queda como registro del evento (y manda su propia notificación a la
    hora). El bot solo avisa con `google_calendar_lead_days` de anticipación, y
    ese aviso es una Task normal para reusar scheduler, botones e insistencia.
    """
    if not google_calendar.is_configured():
        return MessageResult(
            reply=(
                "Todavía no conecto tu Google Calendar. Falta cargar la cuenta de "
                "servicio y compartir el calendario con ella."
            )
        )

    title = (intent.task or "").strip()
    if not title:
        return MessageResult(reply="¿Qué cita quieres agendar?")

    datetime_text = (intent.datetime_text or "").strip()
    start = resolve_datetime(datetime_text, user.timezone) if datetime_text else None
    if start is None:
        # ponytail: sin estado pendiente para citas. Una cita sin fecha es rara y
        # pedirla completa evita duplicar la máquina de aclaraciones.
        return MessageResult(
            reply=f'¿Para cuándo agendo "{title}"? Dime día y hora, por ejemplo: "el jueves a las 10".'
        )

    if start <= datetime.now(UTC):
        return MessageResult(reply="Esa hora ya pasó. Indícame una fecha futura.")

    try:
        link = google_calendar.create_event(
            summary=title,
            start=start.astimezone(ZoneInfo(user.timezone)),
            user_tz=user.timezone,
            duration_minutes=settings.google_event_duration_minutes,
        )
    except google_calendar.CalendarError as e:
        logger.warning("event=calendar_error user_id=%s detail=%s", user.telegram_user_id, e)
        event_log.emit(db, "calendar_error", user.id)
        return MessageResult(
            reply=(
                "No pude agendar en Google Calendar. Revisa que el calendario siga "
                "compartido con la cuenta de servicio."
            )
        )

    logger.info("event=calendar_event_created user_id=%s starts_at=%s",
                user.telegram_user_id, start.isoformat())
    event_log.emit(db, "calendar_event_created", user.id, starts_at=start.isoformat())

    local = start.astimezone(ZoneInfo(user.timezone))
    when = local.strftime("%d/%m a las %H:%M")
    lead_days = settings.google_calendar_lead_days
    remind_at = google_calendar.reminder_time(start, lead_days)

    if remind_at is None:
        # El evento cae dentro de la ventana de anticipación: no tiene sentido
        # avisar de algo que el usuario acaba de agendar.
        reply = f"📅 Agendado: {title}\n{when}\n\nGoogle Calendar te avisará a la hora."
        return MessageResult(reply=reply + _link_line(link))

    task = task_repository.create_task(
        db=db, user_id=user.id, title=f"📅 {title} ({when})", due_at=remind_at, recurrence=None
    )
    dias = "día" if lead_days == 1 else "días"
    reply = (
        f"📅 Agendado: {title}\n{when}\n\n"
        f"Te aviso por aquí {lead_days} {dias} antes."
    )
    return MessageResult(reply=reply + _link_line(link), task=task)


def _link_line(link: str) -> str:
    return f"\n{link}" if link else ""


# --- Recurrencia ---

VALID_RECURRENCES = {"daily", "weekly", "monthly"}

RECURRENCE_ES = {"daily": "todos los días", "weekly": "cada semana", "monthly": "cada mes"}


def next_occurrence(due_at: datetime, recurrence: str, user_tz: str) -> datetime:
    """Siguiente ocurrencia futura de una tarea recurrente, en UTC.

    Se calcula en hora local para que la hora se mantenga estable aunque cambie
    el horario de verano. monthly conserva el día del mes (29/30/31 se ajustan
    al último día cuando el mes es más corto). Si la tarea estaba atrasada,
    avanza las ocurrencias necesarias hasta quedar en el futuro.
    """
    tz = ZoneInfo(user_tz)
    now = datetime.now(tz)
    nxt = _advance_one(due_at.astimezone(tz), recurrence)  # siempre avanza al menos una
    while nxt <= now:
        nxt = _advance_one(nxt, recurrence)
    return nxt.astimezone(UTC)


def _advance_one(local: datetime, recurrence: str) -> datetime:
    if recurrence == "daily":
        return local + timedelta(days=1)
    if recurrence == "weekly":
        return local + timedelta(days=7)
    # monthly
    year, month = (local.year, local.month + 1) if local.month < 12 else (local.year + 1, 1)
    day = min(local.day, calendar.monthrange(year, month)[1])
    return local.replace(year=year, month=month, day=day)


# --- Consultas naturales ---


def _handle_list_tasks(db: Session, user: User, intent: ParsedIntent) -> MessageResult:
    scope = intent.scope if intent.scope in {"today", "tomorrow", "all"} else "all"
    if scope == "today":
        tasks = task_repository.get_todays_tasks(db=db, user_id=user.id, user_tz=user.timezone)
        return MessageResult(reply=format_todays_tasks(tasks, user.timezone))
    if scope == "tomorrow":
        tasks = task_repository.get_tasks_for_day(
            db=db, user_id=user.id, user_tz=user.timezone, day_offset=1
        )
        if not tasks:
            return MessageResult(reply="No tienes tareas para mañana. ✨")
        return MessageResult(reply=_format_day_tasks("📅 Tareas de mañana", tasks, user.timezone))
    tasks = task_repository.get_pending_tasks(db=db, user_id=user.id)
    return MessageResult(reply=format_pending_tasks(tasks, user.timezone))


def _handle_query_expenses(db: Session, user: User) -> MessageResult:
    from app.services.expense_service import format_weekly_expenses, get_current_week_expenses

    expenses = get_current_week_expenses(db=db, user=user)
    return MessageResult(reply=format_weekly_expenses(expenses))


def _format_day_tasks(header: str, tasks, user_tz: str) -> str:
    tz = ZoneInfo(user_tz)
    lines = [f"{header}\n"]
    for i, task in enumerate(tasks, 1):
        due_local = task.due_at.astimezone(tz)
        lines.append(f"{i}. {_title_with_recurrence(task)}\n   🕒 {due_local.strftime('%H:%M')}")
    return "\n".join(lines)


# Categorías válidas que el backend acepta del LLM. Cualquier otra -> "otros".
VALID_CATEGORIES = {"comida", "transporte", "salud", "hogar", "ocio", "servicios", "otros"}


def _handle_expense(db: Session, user: User, intent: ParsedIntent) -> MessageResult:
    """Valida y registra un gasto propuesto por el LLM. El backend manda."""
    amount = intent.amount
    if amount is None or amount <= 0:
        return MessageResult(
            reply='No entendí el monto. Prueba con algo como "gasté 8 lucas en sushi".'
        )
    description = (intent.description or "").strip()
    if not description:
        return MessageResult(reply="¿En qué fue el gasto? Ejemplo: \"gasté 5000 en café\".")

    category = (intent.category or "otros").strip().lower()
    if category not in VALID_CATEGORIES:
        category = "otros"

    expense = expense_repository.create_expense(
        db=db, user_id=user.id, amount=amount, description=description, category=category
    )
    logger.info(
        "event=expense_created user_id=%s expense_id=%s amount=%s category=%s",
        user.telegram_user_id,
        expense.id,
        amount,
        category,
    )
    event_log.emit(
        db,
        "expense_created",
        user.id,
        expense_id=expense.id,
        amount=amount,
        category=category,
        source="llm",
    )
    return MessageResult(reply=format_expense_confirmation(expense))


_CANCEL_WORDS = {"cancelar", "olvídalo", "olvidalo", "déjalo", "dejalo", "no importa", "cancela"}


def _is_cancellation(text: str) -> bool:
    return text.strip().lower().rstrip(".!") in _CANCEL_WORDS


def _title_with_recurrence(task: Task) -> str:
    recurrence = getattr(task, "recurrence", None)
    if recurrence in VALID_RECURRENCES:
        return f"{task.title} 🔁"
    return task.title


def format_task_confirmation(task: Task, user_tz: str) -> str:
    tz = ZoneInfo(user_tz)
    due_local = task.due_at.astimezone(tz)
    date_str = _format_date(due_local)
    time_str = due_local.strftime("%H:%M")
    text = (
        f"✅ Recordatorio creado\n\n"
        f"📝 Tarea: {task.title}\n"
        f"📅 Fecha: {date_str}\n"
        f"🕒 Hora: {time_str}"
    )
    recurrence = getattr(task, "recurrence", None)
    if recurrence in VALID_RECURRENCES:
        text += f"\n🔁 Se repite: {RECURRENCE_ES[recurrence]}"
    return text


def format_pending_tasks(tasks: list[Task], user_tz: str) -> str:
    if not tasks:
        return "No tienes tareas pendientes. ✨"

    tz = ZoneInfo(user_tz)
    lines = ["📋 Tareas pendientes\n"]
    for i, task in enumerate(tasks, 1):
        due_local = task.due_at.astimezone(tz)
        date_str = _format_date(due_local)
        time_str = due_local.strftime("%H:%M")
        lines.append(f"{i}. {_title_with_recurrence(task)}\n   📅 {date_str}, {time_str}")

    return "\n".join(lines)


def format_todays_tasks(tasks: list[Task], user_tz: str) -> str:
    if not tasks:
        return "No tienes tareas para hoy. ✨"

    tz = ZoneInfo(user_tz)
    lines = ["📅 Tareas de hoy\n"]
    for i, task in enumerate(tasks, 1):
        due_local = task.due_at.astimezone(tz)
        time_str = due_local.strftime("%H:%M")
        lines.append(f"{i}. {_title_with_recurrence(task)}\n   🕒 {time_str}")

    return "\n".join(lines)


def _format_date(dt: datetime) -> str:
    days = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
    months = [
        "enero",
        "febrero",
        "marzo",
        "abril",
        "mayo",
        "junio",
        "julio",
        "agosto",
        "septiembre",
        "octubre",
        "noviembre",
        "diciembre",
    ]
    day_name = days[dt.weekday()]
    month_name = months[dt.month - 1]
    return f"{day_name} {dt.day} de {month_name}"

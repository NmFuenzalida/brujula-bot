"""Interpreta mensajes en lenguaje natural y extrae título y fecha/hora."""

import logging
import re
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from app.config import settings

logger = logging.getLogger(__name__)

# Días de la semana en español
DAYS_ES = {
    "lunes": 0,
    "martes": 1,
    "miércoles": 2,
    "miercoles": 2,
    "jueves": 3,
    "viernes": 4,
    "sábado": 5,
    "sabado": 5,
    "domingo": 6,
}

# Prefijos que indican un recordatorio — se usan para extraer el título
REMINDER_PREFIXES = [
    r"recuérdame\s+",
    r"recuerdame\s+",
    r"avísame\s+",
    r"avisame\s+",
    r"escríbeme\s+",
    r"escribeme\s+",
    r"mándame\s+",
    r"mandame\s+",
    r"envíame\s+",
    r"enviame\s+",
    r"dime\s+",
    r"recordarme\s+",
    r"recordatorio\s+",
    r"reminder\s+",
]

# Hora con minutos opcionales y sufijo meridiano opcional ("am", "pm", "de la mañana",
# "de la tarde", "de la noche"). El texto llega normalizado: sin tildes, en minúsculas.
_HOUR = r"(?P<hour>\d{1,2})(?:[:.](?P<minute>\d{2}))?"
_MERIDIEM = r"(?:\s*(?P<mer>a\.?m\.?|p\.?m\.?|de\s+la\s+manana|de\s+la\s+madrugada|de\s+la\s+tarde|de\s+la\s+noche))?"

# Prefijo opcional de día de la semana: "el lunes", "lunes", "este lunes", "el próximo lunes"
_WEEKDAY = (
    r"(?:el\s+|este\s+)?(?:proximo\s+)?(?P<dayname>" + "|".join(DAYS_ES.keys()) + r")"
)

# Nombres de mes en español (sin tildes; el texto llega normalizado). "setiembre" es
# una variante chilena de "septiembre".
_MONTH_NAMES = (
    "enero|febrero|marzo|abril|mayo|junio|julio|agosto|"
    "septiembre|setiembre|octubre|noviembre|diciembre"
)
# "21 de junio", "el 3 de julio", "21 de junio de 2027" / "del 2027"
_DATE_MONTH = (
    r"(?:el\s+)?(?P<mday>\d{1,2})\s+de\s+(?P<monthname>" + _MONTH_NAMES + r")"
    r"(?:\s+del?\s+(?P<year>\d{4}))?"
)

# Patrones de tiempo — orden importa: más específicos primero
TIME_PATTERNS = [
    # Modismos chilenos de duración relativa — se resuelven sin LLM (cero tokens)
    (r"(?:en\s+)?una\s+hora\s+y\s+media", "rel_90min"),
    (r"(?:en\s+)?un\s+par\s+de\s+horas?", "rel_2h"),
    (r"(?:en\s+)?(?:un\s+)?cuarto\s+de\s+hora", "rel_15min"),
    (r"(?:en\s+)?media\s+hora", "rel_30min"),
    # "mediodía" / "medianoche" (texto ya viene sin tildes)
    (r"(?:al?\s+)?mediodia", "noon"),
    (r"(?:a\s+la\s+)?medianoche", "midnight"),
    # "mañana después del almuerzo", "hoy en la tarde"
    (r"(?P<dayword>hoy|ma[ñn]ana)\s+(?:despu[eé]s\s+del\s+almuerzo|en\s+la\s+tarde)", "day_part_afternoon"),
    (r"(?P<dayword>hoy|ma[ñn]ana)\s+(?:en\s+la\s+ma[ñn]ana|por\s+la\s+ma[ñn]ana)", "day_part_morning"),
    (r"(?P<dayword>hoy|ma[ñn]ana)\s+(?:en\s+la\s+noche|por\s+la\s+noche)", "day_part_night"),
    # "en X minutos"
    (r"en\s+(?P<num>\d+)\s+minutos?", "minutes"),
    # "en X horas"
    (r"en\s+(?P<num>\d+)\s+horas?", "hours"),
    # "hoy a las HH:MM" o "hoy a las H"
    (rf"hoy\s+a\s+las?\s+{_HOUR}{_MERIDIEM}", "today"),
    # "mañana a las HH:MM"
    (rf"ma[ñn]ana\s+a\s+las?\s+{_HOUR}{_MERIDIEM}", "tomorrow"),
    # "el lunes / próximo lunes / este martes ... a las HH:MM"
    (rf"{_WEEKDAY}\s+a\s+las?\s+{_HOUR}{_MERIDIEM}", "weekday"),
    # "el DD/MM a las HH:MM"
    (rf"el\s+(?P<day>\d{{1,2}})[/\-](?P<month>\d{{1,2}})\s+a\s+las?\s+{_HOUR}{_MERIDIEM}", "date"),
    # "el 5 a las 10" — día del mes sin mes (próxima ocurrencia de ese día)
    (rf"el\s+(?P<mday>\d{{1,2}})\s+a\s+las?\s+{_HOUR}{_MERIDIEM}", "month_day"),
    # "21 de junio a las 10" — fecha con mes explícito y hora. Antes de time_only,
    # que si no se quedaría solo con "a las 10" y perdería la fecha.
    (rf"{_DATE_MONTH}\s+a\s+las?\s+{_HOUR}{_MERIDIEM}", "date_month"),
    # "21 de junio" — fecha con mes pero sin hora: se pedirá la hora aparte.
    (_DATE_MONTH, "date_month_no_time"),
    # "a las HH:MM" (sin prefijo de día — se asume hoy, o mañana si ya pasó)
    (rf"a\s+las?\s+{_HOUR}{_MERIDIEM}", "time_only"),
]

MONTHS_ES = {
    "enero": 1,
    "febrero": 2,
    "marzo": 3,
    "abril": 4,
    "mayo": 5,
    "junio": 6,
    "julio": 7,
    "agosto": 8,
    "septiembre": 9,
    "setiembre": 9,
    "octubre": 10,
    "noviembre": 11,
    "diciembre": 12,
}


@dataclass
class ParsedTask:
    title: str
    due_at: datetime  # siempre UTC aware


@dataclass
class ParseError:
    message: str


def resolve_datetime(datetime_text: str, user_timezone: str) -> datetime | None:
    """Convierte un texto temporal en español a datetime UTC, o None si no se puede.

    Resolución determinística (sin LLM, sin tokens). Reutiliza los patrones existentes.
    """
    if not datetime_text:
        return None
    tz = ZoneInfo(user_timezone)
    now_local = datetime.now(tz)
    normalized = _normalize_text(datetime_text).lower().strip()
    due_at = _extract_datetime(normalized, now_local, tz)
    if due_at is None:
        # Continuaciones: el usuario responde solo una hora ("16:20", "9", "15.30")
        # sin el prefijo "a las". Lo aceptamos como hora del día.
        due_at = _extract_bare_time(normalized, now_local)
    return due_at.astimezone(UTC) if due_at else None


# --- Horario flexible ---------------------------------------------------------
# Expresiones sin hora concreta que la gente usa a diario. Se resuelven de forma
# determinística a `settings.flexible_reminder_hour`; el backend nunca las aplica
# en silencio: la confirmación dice qué hora quedó.
_VAGUE_TIME = (
    r"(?:durante\s+el\s+dia|en\s+el\s+dia|en\s+algun\s+momento|"
    r"mas\s+tarde|mas\s+rato|al\s+rato|luego|cuando\s+puedas?|cuando\s+pueda)"
)
_FLEXIBLE_RE = re.compile(rf"(?:(?P<day>hoy|manana)\s*)?(?P<vague>{_VAGUE_TIME})?")
_DAY_WORD_RE = re.compile(r"\b(?:hoy|manana)\b")
# Nadie quiere un recordatorio de madrugada: pasada esta hora se deja para mañana.
LATEST_REMINDER_HOUR = 22


def has_day_word(text: str) -> bool:
    """¿El texto trae su propio día ('hoy', 'mañana')?"""
    return _DAY_WORD_RE.search(_normalize_text(text).lower()) is not None


def resolve_flexible_datetime(
    datetime_text: str, user_timezone: str, hour: int | None = None
) -> datetime | None:
    """Resuelve 'hoy', 'mañana', 'durante el día', 'más tarde', 'cuando puedas'.

    Devuelve UTC aware, o None si el texto no es una de esas expresiones. Se usa
    solo cuando `resolve_datetime` no encontró una hora explícita.
    """
    if not datetime_text:
        return None
    hour = settings.flexible_reminder_hour if hour is None else hour
    tz = ZoneInfo(user_timezone)
    now = datetime.now(tz)
    normalized = _normalize_text(datetime_text).lower().strip(" .,;:!¡¿?")
    match = _FLEXIBLE_RE.fullmatch(normalized)
    if not match or not (match.group("day") or match.group("vague")):
        return None

    if match.group("day") == "manana":
        target = now + timedelta(days=1)
        return target.replace(hour=hour, minute=0, second=0, microsecond=0).astimezone(UTC)

    # "hoy" o expresión vaga: la hora flexible de hoy si todavía no pasa.
    target = now.replace(hour=hour, minute=0, second=0, microsecond=0)
    if target > now:
        return target.astimezone(UTC)
    return _next_reasonable_slot(now, hour).astimezone(UTC)


def _next_reasonable_slot(now: datetime, flexible_hour: int) -> datetime:
    """La hora flexible de hoy ya pasó: la próxima hora en punto con margen."""
    candidate = now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    if candidate - now < timedelta(minutes=30):
        candidate += timedelta(hours=1)
    if candidate.hour >= LATEST_REMINDER_HOUR or candidate.day != now.day:
        return (now + timedelta(days=1)).replace(
            hour=flexible_hour, minute=0, second=0, microsecond=0
        )
    return candidate


_BARE_TIME_RE = re.compile(
    rf"(?:a\s+)?(?:las?\s+)?{_HOUR}{_MERIDIEM}\s*(?:hrs?|horas?)?"
)


def match_bare_time(text: str) -> tuple[int, int] | None:
    """Reconoce una hora suelta ('16:20', '9', '10 am', '9 de la mañana') -> (hora, minuto).

    Devuelve None si el texto no es solo una hora. Usado por las continuaciones para
    combinar la hora respondida con una fecha pendiente.
    """
    normalized = _normalize_text(text).lower().strip()
    match = _BARE_TIME_RE.fullmatch(normalized)
    if not match:
        return None
    hour = _apply_meridiem(int(match.group("hour")), match.group("mer"))
    minute = int(match.group("minute")) if match.group("minute") else 0
    if hour is None or hour > 23 or minute > 59:
        return None
    return hour, minute


def _extract_bare_time(text: str, now: datetime) -> datetime | None:
    """Interpreta una hora suelta tipo '16:20', '9', '10 am'. Si ya pasó hoy, va a mañana."""
    parsed = match_bare_time(text)
    if parsed is None:
        return None
    hour, minute = parsed
    candidate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if candidate <= now:
        candidate += timedelta(days=1)
    return candidate


def _apply_meridiem(hour: int, mer: str | None) -> int | None:
    """Convierte hora de 12h a 24h según el sufijo. None si la combinación es inválida."""
    if not mer:
        return hour
    mer = re.sub(r"\s+", " ", mer.strip())
    if hour < 1 or hour > 12:
        return None  # "13 pm" no existe
    if mer.startswith("p") or "tarde" in mer or "noche" in mer:
        if "noche" in mer and hour == 12:
            return 0  # "12 de la noche" = medianoche
        return hour + 12 if hour < 12 else hour
    # am / "de la mañana" / "de la madrugada"
    return 0 if hour == 12 else hour


def parse_reminder(text: str, user_timezone: str = "America/Santiago") -> ParsedTask | ParseError:
    """Parser determinístico (regex) puro. Se mantiene como fallback y para tests.

    El flujo principal usa el LLM (ver parser_llm.parse_message); esta función ya no
    llama a ningún proveedor externo.
    """
    tz = ZoneInfo(user_timezone)
    now_local = datetime.now(tz)
    text_lower = _normalize_text(text).lower().strip()

    due_at = _extract_datetime(text_lower, now_local, tz)
    if due_at is None:
        return ParseError(
            message=(
                "No logré identificar cuándo debo recordártelo. "
                "Prueba escribiendo algo como:\n"
                '• "Recuérdame comprar café mañana a las 18:00"\n'
                '• "Avísame en 30 minutos que debo llamar a Juan"\n'
                '• "Recuérdame el viernes a las 09:00 enviar el informe"'
            )
        )

    title = _extract_title(text_lower)
    if not title:
        title = "Recordatorio"

    return ParsedTask(title=title, due_at=due_at.astimezone(UTC))


def _extract_datetime(text: str, now: datetime, tz: ZoneInfo) -> datetime | None:
    for pattern, kind in TIME_PATTERNS:
        match = re.search(pattern, text, re.IGNORECASE)
        if not match:
            continue

        # Modismos chilenos de duración relativa
        if kind == "rel_30min":
            return now + timedelta(minutes=30)
        if kind == "rel_15min":
            return now + timedelta(minutes=15)
        if kind == "rel_90min":
            return now + timedelta(minutes=90)
        if kind == "rel_2h":
            return now + timedelta(hours=2)
        if kind == "noon":
            candidate = now.replace(hour=12, minute=0, second=0, microsecond=0)
            return candidate + timedelta(days=1) if candidate <= now else candidate
        if kind == "midnight":
            candidate = now.replace(hour=0, minute=0, second=0, microsecond=0)
            return candidate + timedelta(days=1) if candidate <= now else candidate

        if kind == "minutes":
            minutes = int(match.group("num"))
            return now + timedelta(minutes=minutes)

        if kind == "hours":
            hours = int(match.group("num"))
            return now + timedelta(hours=hours)

        if kind in {"day_part_afternoon", "day_part_morning", "day_part_night"}:
            day_word = match.group("dayword").lower()
            target = now + timedelta(days=1) if re.search(r"ma[ñn]ana", day_word) else now
            hour = {
                "day_part_morning": 9,
                "day_part_afternoon": 14,
                "day_part_night": 20,
            }[kind]
            return target.replace(hour=hour, minute=0, second=0, microsecond=0)

        if kind == "date_month_no_time":
            # "21 de junio" sin hora: hay fecha pero falta la hora. Devolvemos None
            # para que el flujo pida la hora (task_service conserva el texto de la
            # fecha y luego combina la hora que responda el usuario).
            return None

        # Patrones con hora explícita: today, tomorrow, weekday, date, date_month, time_only
        hour = _apply_meridiem(int(match.group("hour")), match.group("mer"))
        minute = int(match.group("minute")) if match.group("minute") else 0
        if hour is None or hour > 23 or minute > 59:
            continue

        if kind == "today":
            return now.replace(hour=hour, minute=minute, second=0, microsecond=0)

        if kind == "tomorrow":
            tomorrow = now + timedelta(days=1)
            return tomorrow.replace(hour=hour, minute=minute, second=0, microsecond=0)

        if kind == "weekday":
            day_name = match.group("dayname").lower()
            target_weekday = DAYS_ES.get(day_name)
            if target_weekday is None:
                continue
            days_ahead = (target_weekday - now.weekday()) % 7
            # Mismo día: "próximo lunes" un lunes = el de la otra semana;
            # sin "próximo", solo saltar si la hora ya pasó.
            if days_ahead == 0 and ("proximo" in match.group(0) or now.hour >= hour):
                days_ahead = 7
            target = now + timedelta(days=days_ahead)
            return target.replace(hour=hour, minute=minute, second=0, microsecond=0)

        if kind == "time_only":
            candidate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if candidate <= now:
                candidate += timedelta(days=1)
            return candidate

        if kind == "date":
            day = int(match.group("day"))
            month = int(match.group("month"))
            year = now.year
            try:
                target = datetime(year, month, day, hour, minute, tzinfo=tz)
                if target < now:
                    target = target.replace(year=year + 1)
                return target
            except ValueError:
                continue

        if kind == "date_month":
            # "21 de junio a las 10": día + mes por nombre, con hora. Si trae año
            # explícito se respeta; si no y la fecha ya pasó este año, va al próximo.
            day = int(match.group("mday"))
            month = MONTHS_ES.get(match.group("monthname"))
            if month is None:
                continue
            year_text = match.group("year")
            year = int(year_text) if year_text else now.year
            try:
                target = datetime(year, month, day, hour, minute, tzinfo=tz)
            except ValueError:
                continue  # ej. 31 de febrero
            if not year_text and target < now:
                target = target.replace(year=year + 1)
            return target

        if kind == "month_day":
            # "el 5 a las 10": la próxima ocurrencia de ese día del mes.
            day = int(match.group("mday"))
            if day < 1 or day > 31:
                continue
            year, month = now.year, now.month
            for _ in range(13):  # busca el primer mes donde el día exista y sea futuro
                try:
                    target = datetime(year, month, day, hour, minute, tzinfo=tz)
                    if target > now:
                        return target
                except ValueError:
                    pass  # ej. 31 en un mes de 30 días
                month += 1
                if month > 12:
                    month, year = 1, year + 1
            continue

    return None


def extract_title(text: str) -> str:
    """Título limpio de un mensaje crudo: sin prefijos ni expresión temporal."""
    return _extract_title(_normalize_text(text).lower().strip())


# Aperturas de pregunta: una consulta informativa nunca debe volverse tarea.
_QUESTION_STARTERS = (
    "que ", "que?", "cual", "cuales", "cuanto", "cuanta", "como ", "cuando", "donde",
    "quien", "por que", "para que", "sabes", "puedes", "podrias", "me puedes",
)


def looks_like_question(text: str) -> bool:
    """Heurística conservadora para no convertir preguntas en recordatorios."""
    stripped = text.strip()
    if "?" in stripped or "¿" in stripped:
        return True
    return _normalize_text(stripped).lower().startswith(_QUESTION_STARTERS)


def _extract_title(text: str) -> str:
    # Eliminar prefijos de recordatorio
    for prefix in REMINDER_PREFIXES:
        text = re.sub(prefix, "", text, flags=re.IGNORECASE)

    # Eliminar la parte temporal del mensaje (texto ya normalizado, sin tildes)
    _hora = r"\d{1,2}(?:[:.]\d{2})?(?:\s*(?:a\.?m\.?|p\.?m\.?|de\s+la\s+manana|de\s+la\s+madrugada|de\s+la\s+tarde|de\s+la\s+noche))?"
    time_removals = [
        r"en\s+\d+\s+minutos?",
        r"en\s+\d+\s+horas?",
        r"(?:hoy|manana)\s+(?:despues\s+del\s+almuerzo|en\s+la\s+tarde|en\s+la\s+manana|por\s+la\s+manana|en\s+la\s+noche|por\s+la\s+noche)",
        rf"hoy\s+a\s+las?\s+{_hora}",
        rf"manana\s+a\s+las?\s+{_hora}",
        r"(?:el\s+|este\s+)?(?:proximo\s+)?(?:"
        + "|".join(DAYS_ES.keys())
        + rf")\s+a\s+las?\s+{_hora}",
        rf"el\s+\d{{1,2}}[/\-]\d{{1,2}}\s+a\s+las?\s+{_hora}",
        rf"el\s+\d{{1,2}}\s+a\s+las?\s+{_hora}",
        # "21 de junio (de 2027) a las 10" y "21 de junio" sin hora
        rf"(?:el\s+)?\d{{1,2}}\s+de\s+(?:{_MONTH_NAMES})(?:\s+del?\s+\d{{4}})?(?:\s+a\s+las?\s+{_hora})?",
        r"todos\s+los\s+(?:dias|meses|"
        + "|".join(DAYS_ES.keys())
        + r")s?",
        r"cada\s+(?:dia|semana|mes)",
        rf"\ba\s+las?\s+{_hora}\b",
        r"\bque\s+debo\b",
        r"\bque\b",
    ]
    for pattern in time_removals:
        text = re.sub(pattern, "", text, flags=re.IGNORECASE)

    # Limpiar espacios y puntuación sobrante
    text = re.sub(r"\s+", " ", text).strip(" .,;:-")
    return text.capitalize() if text else ""


def _normalize_text(text: str) -> str:
    normalized = unicodedata.normalize("NFD", text)
    return "".join(char for char in normalized if unicodedata.category(char) != "Mn")

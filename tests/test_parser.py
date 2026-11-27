from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.services.parser_service import (
    ParsedTask,
    ParseError,
    parse_reminder,
    resolve_datetime,
    resolve_flexible_datetime,
)

TZ = "America/Santiago"
LOCAL_TZ = ZoneInfo(TZ)


def now_local():
    return datetime.now(LOCAL_TZ)


def test_en_minutos():
    result = parse_reminder("Recuérdame llamar a Juan en 30 minutos", TZ)
    assert isinstance(result, ParsedTask)
    expected = datetime.now(UTC) + timedelta(minutes=30)
    diff = abs((result.due_at - expected).total_seconds())
    assert diff < 5
    assert "juan" in result.title.lower()


def test_en_minuto_singular():
    """Bug de producción: "en 2 minuto" (sin la s) debe resolverse igual."""
    result = parse_reminder("Recuérdame probar reemplazo de mensaje en 2 minuto", TZ)
    assert isinstance(result, ParsedTask)
    expected = datetime.now(UTC) + timedelta(minutes=2)
    assert abs((result.due_at - expected).total_seconds()) < 5
    assert result.title.lower() == "probar reemplazo de mensaje"
    assert "minuto" not in result.title.lower()


def test_en_horas():
    result = parse_reminder("Avísame en 2 horas", TZ)
    assert isinstance(result, ParsedTask)
    expected = datetime.now(UTC) + timedelta(hours=2)
    diff = abs((result.due_at - expected).total_seconds())
    assert diff < 5


def test_manana():
    result = parse_reminder("Recuérdame comprar café mañana a las 18:00", TZ)
    assert isinstance(result, ParsedTask)
    due_local = result.due_at.astimezone(LOCAL_TZ)
    tomorrow = now_local() + timedelta(days=1)
    assert due_local.day == tomorrow.day
    assert due_local.hour == 18
    assert due_local.minute == 0
    assert "café" in result.title.lower() or "cafe" in result.title.lower()


def test_manana_despues_del_almuerzo():
    result = parse_reminder("Recuérdame llamar al peluquero mañana después del almuerzo", TZ)
    assert isinstance(result, ParsedTask)
    due_local = result.due_at.astimezone(LOCAL_TZ)
    tomorrow = now_local() + timedelta(days=1)
    assert due_local.day == tomorrow.day
    assert due_local.hour == 14
    assert due_local.minute == 0
    assert "peluquero" in result.title.lower()


def test_hoy():
    result = parse_reminder("Recuérdame la reunión hoy a las 15:30", TZ)
    assert isinstance(result, ParsedTask)
    due_local = result.due_at.astimezone(LOCAL_TZ)
    assert due_local.day == now_local().day
    assert due_local.hour == 15
    assert due_local.minute == 30


def test_dia_semana():
    result = parse_reminder("Recuérdame enviar el informe el viernes a las 09:00", TZ)
    assert isinstance(result, ParsedTask)
    due_local = result.due_at.astimezone(LOCAL_TZ)
    assert due_local.weekday() == 4  # viernes
    assert due_local.hour == 9


def test_sin_fecha_devuelve_error():
    result = parse_reminder("Recuérdame comprar pan", TZ)
    assert isinstance(result, ParseError)
    assert "identificar" in result.message.lower()


def test_titulo_limpio():
    result = parse_reminder("Recuérdame comprar café mañana a las 18:00", TZ)
    assert isinstance(result, ParsedTask)
    # El título no debe contener "recuérdame" ni "mañana a las"
    assert "recuérdame" not in result.title.lower()
    assert "mañana" not in result.title.lower()
    assert "18" not in result.title


def test_continuacion_hora_pelada():
    # El usuario responde solo la hora a una aclaración (sin "a las").
    for txt in ["16:20", "9", "15.30", "las 8"]:
        result = resolve_datetime(txt, TZ)
        assert result is not None, f"no resolvió {txt!r}"
        assert result.tzinfo == UTC


def test_continuacion_hora_invalida():
    assert resolve_datetime("25:00", TZ) is None
    assert resolve_datetime("hola", TZ) is None
    assert resolve_datetime("13 pm", TZ) is None  # combinación 12h inválida


def test_continuacion_am_pm():
    # Respuestas de hora con meridiano (bug: "10 am" no se entendía)
    casos = {
        "10 am": 10,
        "10 AM": 10,
        "9 de la mañana": 9,
        "9 pm": 21,
        "10 de la noche": 22,
        "3 de la tarde": 15,
        "12 pm": 12,
        "12 de la noche": 0,
    }
    for txt, hora in casos.items():
        result = resolve_datetime(txt, TZ)
        assert result is not None, f"no resolvió {txt!r}"
        assert result.astimezone(LOCAL_TZ).hour == hora, txt


def test_proximo_dia_semana():
    # Bug del screenshot: "Próximo lunes a las 9:00" caía en "a las 9" genérico.
    result = resolve_datetime("próximo lunes a las 9:00", TZ)
    assert result is not None
    due_local = result.astimezone(LOCAL_TZ)
    assert due_local.weekday() == 0  # lunes
    assert due_local.hour == 9
    assert due_local > now_local()


def test_dia_semana_sin_articulo():
    # "viernes a las 10 am" sin "el"
    result = resolve_datetime("viernes a las 10 am", TZ)
    assert result is not None
    due_local = result.astimezone(LOCAL_TZ)
    assert due_local.weekday() == 4
    assert due_local.hour == 10


def test_dia_del_mes():
    # "el 5 a las 10": próxima ocurrencia del día 5 (este mes si aún no pasa, si no el siguiente)
    result = resolve_datetime("el 5 a las 10", TZ)
    assert result is not None
    due_local = result.astimezone(LOCAL_TZ)
    assert due_local.day == 5
    assert due_local.hour == 10
    assert due_local > now_local()


def test_el_proximo_dia_con_meridiano():
    result = resolve_datetime("el próximo jueves a las 9 de la mañana", TZ)
    assert result is not None
    due_local = result.astimezone(LOCAL_TZ)
    assert due_local.weekday() == 3
    assert due_local.hour == 9


def test_fecha_con_mes_explicito():
    # Bug del screenshot: "21 de junio ... a las 10 am" se agendaba para HOY porque
    # ningún patrón leía "21 de junio" y caía en "a las 10".
    result = resolve_datetime("21 de junio a las 10 am", TZ)
    assert result is not None
    due_local = result.astimezone(LOCAL_TZ)
    assert (due_local.day, due_local.month) == (21, 6)
    assert due_local.hour == 10
    assert due_local > now_local()


def test_fecha_con_mes_y_articulo():
    result = resolve_datetime("el 3 de julio a las 9", TZ)
    assert result is not None
    due_local = result.astimezone(LOCAL_TZ)
    assert (due_local.day, due_local.month) == (3, 7)
    assert due_local.hour == 9


def test_fecha_con_mes_pasado_va_al_proximo_ano():
    # Una fecha cuyo mes/día ya pasó este año debe agendarse el año siguiente.
    result = resolve_datetime("1 de enero a las 8", TZ)
    assert result is not None
    due_local = result.astimezone(LOCAL_TZ)
    assert (due_local.day, due_local.month) == (1, 1)
    assert due_local > now_local()


def test_fecha_con_mes_variante_setiembre():
    result = resolve_datetime("21 de setiembre a las 14:30", TZ)
    assert result is not None
    due_local = result.astimezone(LOCAL_TZ)
    assert (due_local.day, due_local.month) == (21, 9)
    assert (due_local.hour, due_local.minute) == (14, 30)


def test_fecha_con_mes_sin_hora_pide_aclaracion():
    # Hay fecha pero falta la hora: resolve_datetime devuelve None para que el
    # flujo conversacional pida la hora (conservando el texto de la fecha).
    assert resolve_datetime("21 de junio", TZ) is None


def test_titulo_limpio_con_fecha_de_mes():
    # El título no debe arrastrar "21 de junio" ni la hora cuando van contiguas
    # (como las entrega el LLM en datetime_text / en una frase ordenada).
    result = parse_reminder("Recuérdame llamar a tío luchín el 21 de junio a las 10 am", TZ)
    assert isinstance(result, ParsedTask)
    titulo = result.title.lower()
    assert "junio" not in titulo
    assert "21" not in result.title
    assert "luchín" in titulo or "luchin" in titulo


def test_modismos_chilenos():
    # Duraciones relativas en lenguaje coloquial, resueltas sin LLM.
    casos = {
        "media hora": 30,
        "en media hora": 30,
        "un cuarto de hora": 15,
        "una hora y media": 90,
        "un par de horas": 120,
    }
    for txt, minutos in casos.items():
        result = resolve_datetime(txt, TZ)
        assert result is not None, f"no resolvió {txt!r}"
        expected = datetime.now(UTC) + timedelta(minutes=minutos)
        assert abs((result - expected).total_seconds()) < 5, txt


def test_due_at_es_utc():
    result = parse_reminder("Avísame en 10 minutos", TZ)
    assert isinstance(result, ParsedTask)
    assert result.due_at.tzinfo is not None
    assert result.due_at.tzinfo == UTC


# --- Horario flexible ("hoy", "mañana", "cuando puedas") ---


def test_flexible_hoy_usa_la_hora_configurada():
    # La hora tiene que seguir siendo futura: "hoy" a una hora ya pasada se corre
    # al siguiente hueco razonable a propósito (test_flexible_hora_pasada_*).
    hora = now_local().hour + 1
    if hora > 23:
        pytest.skip("después de las 23:00 locales no queda hora flexible futura hoy")
    result = resolve_flexible_datetime("hoy", TZ, hour=hora)
    assert result is not None
    local = result.astimezone(LOCAL_TZ)
    assert (local.hour, local.minute) == (hora, 0)
    assert local.date() == now_local().date()


def test_flexible_manana_es_el_dia_siguiente():
    result = resolve_flexible_datetime("mañana", TZ, hour=18)
    assert result is not None
    local = result.astimezone(LOCAL_TZ)
    assert local.date() == (now_local() + timedelta(days=1)).date()
    assert (local.hour, local.minute) == (18, 0)


def test_flexible_expresiones_vagas():
    for texto in ["durante el día", "más tarde", "cuando puedas", "en algún momento"]:
        assert resolve_flexible_datetime(texto, TZ, hour=23) is not None, texto


def test_flexible_hora_pasada_elige_una_futura():
    # La hora flexible de hoy ya pasó: debe caer en el futuro, nunca en el pasado.
    result = resolve_flexible_datetime("hoy", TZ, hour=now_local().hour)
    assert result is not None
    assert result > datetime.now(UTC)


def test_flexible_ignora_textos_con_hora_explicita():
    # Con hora exacta manda resolve_datetime; el flexible no debe entrometerse.
    assert resolve_flexible_datetime("mañana a las 10", TZ) is None
    assert resolve_flexible_datetime("el 5", TZ) is None
    assert resolve_flexible_datetime("", TZ) is None

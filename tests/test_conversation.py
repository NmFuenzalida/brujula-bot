"""Tests del flujo conversacional: aclaración, continuación y cancelación.

Sin red (LLM mockeado) y sin DB real (repositorio mockeado).
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from app.schemas.parsed_intent import ParsedIntent
from app.services import pending_store, task_service


@pytest.fixture
def user():
    return SimpleNamespace(id=1, telegram_user_id=999, timezone="America/Santiago")


@pytest.fixture(autouse=True)
def _clean_store(user):
    pending_store.clear_pending(user.telegram_user_id)
    yield
    pending_store.clear_pending(user.telegram_user_id)


@pytest.fixture(autouse=True)
def _mock_create_task(monkeypatch):
    """Evita tocar la DB: create_task devuelve una tarea falsa."""
    def fake_create(db, user_id, title, due_at, recurrence=None):
        return SimpleNamespace(id=42, title=title, due_at=due_at, recurrence=recurrence)

    monkeypatch.setattr(task_service.task_repository, "create_task", fake_create)


@pytest.fixture(autouse=True)
def _mock_create_expense(monkeypatch):
    """Evita tocar la DB: create_expense devuelve un gasto falso."""
    def fake_create(db, user_id, amount, description, category=None):
        return SimpleNamespace(
            id=7, amount=amount, description=description, category=category
        )

    monkeypatch.setattr(task_service.expense_repository, "create_expense", fake_create)


def _mock_intent(monkeypatch, **kwargs):
    intent = ParsedIntent(**kwargs)
    monkeypatch.setattr(task_service, "parse_message", lambda text: intent)


def test_pide_aclaracion_cuando_falta_hora(monkeypatch, user):
    _mock_intent(
        monkeypatch,
        intent="create_reminder",
        task="comprar pan",
        datetime_text=None,
        needs_clarification=True,
    )
    result = task_service.process_message(db=None, user=user, text="recuérdame comprar pan después de almorzar")
    assert "hora" in result.reply.lower()
    assert result.task is None
    # Quedó pendiente
    assert pending_store.get_pending(user.telegram_user_id) is not None


def test_continuacion_crea_recordatorio(monkeypatch, user):
    pending_store.set_pending(user.telegram_user_id, "comprar pan")
    # No debe llamarse al LLM en una continuación; si lo hace, falla.
    monkeypatch.setattr(task_service, "parse_message", lambda text: (_ for _ in ()).throw(AssertionError("no LLM")))
    result = task_service.process_message(db=None, user=user, text="a las 23:59")
    assert result.task is not None
    assert result.task.title == "comprar pan"
    assert pending_store.get_pending(user.telegram_user_id) is None


def test_cancelacion_de_pendiente(monkeypatch, user):
    pending_store.set_pending(user.telegram_user_id, "comprar pan")
    result = task_service.process_message(db=None, user=user, text="cancelar")
    assert "cancel" in result.reply.lower()
    assert pending_store.get_pending(user.telegram_user_id) is None


def test_continuacion_conserva_fecha_pendiente(monkeypatch, user):
    """Bug del screenshot: pedir 'próximo lunes' sin hora, responder '10 am' y que
    el recordatorio quede el lunes a las 10:00 — no mañana a las 10:00."""
    from zoneinfo import ZoneInfo

    _mock_intent(
        monkeypatch,
        intent="create_reminder",
        task="entrega de educación a Raul",
        datetime_text="próximo lunes",
        needs_clarification=True,
    )
    result = task_service.process_message(
        db=None, user=user, text="Próximo lunes recordar a Raul entrega de educación"
    )
    assert result.task is None  # pidió la hora
    pending = pending_store.get_pending(user.telegram_user_id)
    assert pending is not None
    assert pending.date_text == "próximo lunes"

    # El usuario responde solo la hora, con meridiano
    result = task_service.process_message(db=None, user=user, text="10 am")
    assert result.task is not None
    due_local = result.task.due_at.astimezone(ZoneInfo(user.timezone))
    assert due_local.weekday() == 0  # lunes
    assert due_local.hour == 10
    assert pending_store.get_pending(user.telegram_user_id) is None


def test_continuacion_respuesta_completa_gana_a_fecha_pendiente(monkeypatch, user):
    """Si el usuario repite fecha y hora completas, eso manda sobre la fecha pendiente."""
    from zoneinfo import ZoneInfo

    pending_store.set_pending(user.telegram_user_id, "entrega de educación", date_text="próximo lunes")
    result = task_service.process_message(db=None, user=user, text="próximo viernes a las 9:00")
    assert result.task is not None
    due_local = result.task.due_at.astimezone(ZoneInfo(user.timezone))
    assert due_local.weekday() == 4  # viernes — lo que respondió, no el lunes pendiente
    assert due_local.hour == 9


def test_fecha_explicita_crea_directo(monkeypatch, user):
    _mock_intent(
        monkeypatch,
        intent="create_reminder",
        task="llamar a Juan",
        datetime_text="mañana a las 18:00",
        needs_clarification=False,
    )
    result = task_service.process_message(db=None, user=user, text="avísame mañana a las 18 que llame a juan")
    assert result.task is not None
    assert result.task.title == "llamar a Juan"


def test_chitchat_no_crea_recordatorio(monkeypatch, user):
    _mock_intent(monkeypatch, intent="chitchat")
    result = task_service.process_message(db=None, user=user, text="hola")
    assert result.task is None


def test_unknown_muestra_menu(monkeypatch, user):
    _mock_intent(monkeypatch, intent="unknown")
    result = task_service.process_message(db=None, user=user, text="dame el desglose de la semana")
    assert result.task is None
    assert result.reply == task_service.CAPABILITIES_MENU


def test_gasto_se_registra(monkeypatch, user):
    _mock_intent(
        monkeypatch,
        intent="create_expense",
        amount=8000,
        category="comida",
        description="sushi",
    )
    result = task_service.process_message(db=None, user=user, text="gasté 8 lucas en sushi")
    assert "Gasto registrado" in result.reply
    assert "comida" in result.reply


def test_gasto_categoria_invalida_cae_en_otros(monkeypatch, user):
    _mock_intent(
        monkeypatch,
        intent="create_expense",
        amount=5000,
        category="criptomonedas",  # no está en VALID_CATEGORIES
        description="algo",
    )
    result = task_service.process_message(db=None, user=user, text="gasté 5000 en algo")
    assert "otros" in result.reply


def test_gasto_sin_monto_pide_aclaracion(monkeypatch, user):
    _mock_intent(monkeypatch, intent="create_expense", amount=None, description="sushi")
    result = task_service.process_message(db=None, user=user, text="gasté en sushi")
    assert "monto" in result.reply.lower()


def test_llm_caido_usa_fallback(monkeypatch, user):
    from app.services.llm_client import LLMError

    def boom(text):
        raise LLMError("Groq HTTP 429", status=429)

    monkeypatch.setattr(task_service, "parse_message", boom)
    result = task_service.process_message(db=None, user=user, text="recuérdame algo")
    assert result.reply == task_service.LLM_FALLBACK


def test_llm_caido_rescata_recordatorio_simple(monkeypatch, user):
    """Un 429 no obliga a repetir si el backend entiende la hora por sí solo."""
    from app.services.llm_client import LLMError

    def boom(text):
        raise LLMError("Groq HTTP 429", status=429)

    monkeypatch.setattr(task_service, "parse_message", boom)
    result = task_service.process_message(
        db=None, user=user, text="pasar medicamento a las 10"
    )
    assert result.task is not None
    assert result.task.title.lower() == "pasar medicamento"


def test_llm_caido_no_convierte_pregunta_en_recordatorio(monkeypatch, user):
    from app.services.llm_client import LLMError

    def boom(text):
        raise LLMError("Groq HTTP 429", status=429)

    monkeypatch.setattr(task_service, "parse_message", boom)
    result = task_service.process_message(
        db=None, user=user, text="¿cómo descargo un emulador a las 10?"
    )
    assert result.task is None
    assert result.reply == task_service.LLM_FALLBACK


# --- Frases accionables sin "recuérdame" (reparación determinística) ---


def test_unknown_con_hora_se_repara_como_recordatorio(monkeypatch, user):
    """El LLM no clasificó, pero el texto trae hora: se crea sin gastar otra llamada."""
    _mock_intent(monkeypatch, intent="unknown")
    result = task_service.process_message(
        db=None, user=user, text="descargar emulador de PS2 o FIFA a las 10"
    )
    assert result.task is not None
    assert "emulador" in result.task.title.lower()


def test_unknown_pregunta_informativa_no_crea_tarea(monkeypatch, user):
    _mock_intent(monkeypatch, intent="unknown")
    result = task_service.process_message(
        db=None, user=user, text="¿cómo descargo un emulador de PS2 a las 10?"
    )
    assert result.task is None
    assert result.reply == task_service.CAPABILITIES_MENU


def test_unknown_sin_referencia_temporal_muestra_menu(monkeypatch, user):
    _mock_intent(monkeypatch, intent="unknown")
    result = task_service.process_message(db=None, user=user, text="tradúceme esto al inglés")
    assert result.task is None
    assert result.reply == task_service.CAPABILITIES_MENU


def test_frase_accionable_sin_tiempo_pide_aclaracion_con_opciones(monkeypatch, user):
    """'descargar emulador de PS2 o FIFA' -> pregunta por la hora, no responde unknown."""
    _mock_intent(
        monkeypatch,
        intent="create_reminder",
        task="descargar emulador de PS2 o FIFA",
        datetime_text=None,
        needs_clarification=True,
    )
    result = task_service.process_message(
        db=None, user=user, text="descargar emulador de PS2 o FIFA"
    )
    assert result.task is None
    assert task_service.TIME_OPTIONS_HINT in result.reply
    assert pending_store.get_pending(user.telegram_user_id) is not None


# --- create_reminder incompleto: reparación temporal determinística ---


@pytest.mark.parametrize(
    "texto", ["en 2 minuto", "en 2 minutos"]
)
def test_create_reminder_sin_datetime_text_se_repara_desde_el_mensaje(
    monkeypatch, user, texto
):
    """Bug de producción: el LLM reconoce el recordatorio pero pierde 'en 2 minuto'."""
    mensaje = f"Recuérdame probar reemplazo de mensaje {texto}"
    llamadas = []

    def spy(text):
        llamadas.append(text)
        return ParsedIntent(
            intent="create_reminder",
            task=f"probar reemplazo de mensaje {texto.removeprefix('en ')}",
            datetime_text=None,
            needs_clarification=True,
            missing_fields=["scheduled_at"],
            clarification_question="¿A qué hora quieres que te avise?",
        )

    monkeypatch.setattr(task_service, "parse_message", spy)
    antes = datetime.now(UTC)
    result = task_service.process_message(db=None, user=user, text=mensaje)

    assert result.task is not None
    assert "2 minuto" not in result.task.title
    assert result.task.title.lower() == "probar reemplazo de mensaje"
    delta = result.task.due_at - antes
    assert timedelta(minutes=1, seconds=50) <= delta <= timedelta(minutes=2, seconds=10)
    # Una sola llamada al LLM por mensaje: la reparación es determinística.
    assert len(llamadas) == 1
    assert pending_store.get_pending(user.telegram_user_id) is None


def test_create_reminder_sin_fecha_real_sigue_pidiendo_hora(monkeypatch, user):
    """Sin expresión temporal en el mensaje original, la aclaración se conserva."""
    _mock_intent(
        monkeypatch,
        intent="create_reminder",
        task="comprar pan",
        datetime_text=None,
        needs_clarification=True,
    )
    result = task_service.process_message(db=None, user=user, text="recuérdame comprar pan")
    assert result.task is None
    assert task_service.TIME_OPTIONS_HINT in result.reply
    assert pending_store.get_pending(user.telegram_user_id) is not None


# --- Horario flexible ---


def test_manana_sin_hora_usa_horario_flexible(monkeypatch, user):
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    monkeypatch.setattr(task_service.settings, "flexible_reminder_hour", 18)
    _mock_intent(
        monkeypatch,
        intent="create_reminder",
        task="pasar medicamento",
        datetime_text="mañana",
    )
    result = task_service.process_message(db=None, user=user, text="pasar medicamento mañana")
    assert result.task is not None
    tz = ZoneInfo(user.timezone)
    due_local = result.task.due_at.astimezone(tz)
    assert due_local.date() == (datetime.now(tz) + timedelta(days=1)).date()
    assert (due_local.hour, due_local.minute) == (18, 0)
    # La hora la eligió el bot: tiene que decirlo.
    assert "18:00" in result.reply
    assert "hora exacta" in result.reply


def test_hoy_con_la_hora_flexible_pasada_agenda_en_el_futuro(monkeypatch, user):
    from datetime import UTC, datetime
    from zoneinfo import ZoneInfo

    ahora = datetime.now(ZoneInfo(user.timezone))
    monkeypatch.setattr(task_service.settings, "flexible_reminder_hour", ahora.hour)
    _mock_intent(
        monkeypatch, intent="create_reminder", task="tomar agua", datetime_text="hoy"
    )
    result = task_service.process_message(db=None, user=user, text="tomar agua hoy")
    assert result.task is not None
    assert result.task.due_at > datetime.now(UTC)


def test_continuacion_acepta_hoy_como_respuesta(monkeypatch, user):
    from zoneinfo import ZoneInfo

    monkeypatch.setattr(task_service.settings, "flexible_reminder_hour", 23)
    pending_store.set_pending(user.telegram_user_id, "comprar pan")
    result = task_service.process_message(db=None, user=user, text="hoy")
    assert result.task is not None
    due_local = result.task.due_at.astimezone(ZoneInfo(user.timezone))
    assert (due_local.hour, due_local.minute) == (23, 0)
    assert "23:00" in result.reply


def test_continuacion_cuando_puedas_conserva_la_fecha_pendiente(monkeypatch, user):
    """'21 de junio' + 'cuando puedas' -> el 21 de junio a la hora flexible."""
    from zoneinfo import ZoneInfo

    monkeypatch.setattr(task_service.settings, "flexible_reminder_hour", 18)
    pending_store.set_pending(user.telegram_user_id, "devolver el libro", date_text="21 de junio")
    result = task_service.process_message(db=None, user=user, text="cuando puedas")
    assert result.task is not None
    due_local = result.task.due_at.astimezone(ZoneInfo(user.timezone))
    assert (due_local.day, due_local.month) == (21, 6)
    assert due_local.hour == 18


def test_continuacion_ininteligible_ofrece_las_opciones(monkeypatch, user):
    pending_store.set_pending(user.telegram_user_id, "comprar pan")
    result = task_service.process_message(db=None, user=user, text="qwerty")
    assert result.task is None
    assert task_service.TIME_OPTIONS_HINT in result.reply
    assert pending_store.get_pending(user.telegram_user_id) is not None

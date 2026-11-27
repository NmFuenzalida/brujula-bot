"""Tests de recordatorios recurrentes: next_occurrence y flujo conversacional."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from app.schemas.parsed_intent import ParsedIntent
from app.services import pending_store, task_service
from app.services.task_service import next_occurrence

TZ = "America/Santiago"
LOCAL_TZ = ZoneInfo(TZ)


# --- next_occurrence ---


def _future_local(**kwargs) -> datetime:
    """Un datetime local futuro con campos sobreescribibles."""
    base = datetime.now(LOCAL_TZ) + timedelta(days=1)
    return base.replace(second=0, microsecond=0, **kwargs)


def test_next_occurrence_daily():
    due = _future_local()
    nxt = next_occurrence(due.astimezone(UTC), "daily", TZ).astimezone(LOCAL_TZ)
    assert nxt - due == timedelta(days=1)


def test_next_occurrence_weekly():
    due = _future_local()
    nxt = next_occurrence(due.astimezone(UTC), "weekly", TZ).astimezone(LOCAL_TZ)
    assert nxt - due == timedelta(days=7)
    assert nxt.weekday() == due.weekday()


def test_next_occurrence_monthly_conserva_dia():
    due = datetime(2099, 7, 5, 10, 0, tzinfo=LOCAL_TZ)
    nxt = next_occurrence(due.astimezone(UTC), "monthly", TZ).astimezone(LOCAL_TZ)
    assert (nxt.year, nxt.month, nxt.day) == (2099, 8, 5)
    assert nxt.hour == 10


def test_next_occurrence_monthly_dia_31_se_ajusta(monkeypatch):
    due = datetime(2026, 8, 31, 9, 0, tzinfo=LOCAL_TZ)

    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return due.astimezone(tz)

    monkeypatch.setattr(task_service, "datetime", FrozenDateTime)
    nxt = next_occurrence(due.astimezone(UTC), "monthly", TZ).astimezone(LOCAL_TZ)
    assert (nxt.month, nxt.day) == (9, 30)


def test_next_occurrence_atrasada_avanza_al_futuro():
    # Tarea vencida hace 3 días con recurrencia diaria -> próxima ocurrencia futura
    due = datetime.now(LOCAL_TZ) - timedelta(days=3)
    nxt = next_occurrence(due.astimezone(UTC), "daily", TZ)
    assert nxt > datetime.now(UTC)


# --- Flujo conversacional con recurrencia ---


@pytest.fixture
def user():
    return SimpleNamespace(id=1, telegram_user_id=888, timezone=TZ)


@pytest.fixture(autouse=True)
def _clean_store(user):
    pending_store.clear_pending(user.telegram_user_id)
    yield
    pending_store.clear_pending(user.telegram_user_id)


@pytest.fixture(autouse=True)
def _mock_create_task(monkeypatch):
    def fake_create(db, user_id, title, due_at, recurrence=None):
        return SimpleNamespace(id=42, title=title, due_at=due_at, recurrence=recurrence)

    monkeypatch.setattr(task_service.task_repository, "create_task", fake_create)


def _mock_intent(monkeypatch, **kwargs):
    intent = ParsedIntent(**kwargs)
    monkeypatch.setattr(task_service, "parse_message", lambda text: intent)


def test_recordatorio_mensual_directo(monkeypatch, user):
    _mock_intent(
        monkeypatch,
        intent="create_reminder",
        task="pagar estacionamiento",
        datetime_text="el 5 a las 10",
        recurrence="monthly",
    )
    result = task_service.process_message(
        db=None, user=user, text="recuérdame pagar el estacionamiento todos los meses el 5 a las 10"
    )
    assert result.task is not None
    assert result.task.recurrence == "monthly"
    due_local = result.task.due_at.astimezone(LOCAL_TZ)
    assert due_local.day == 5
    assert due_local.hour == 10
    assert "cada mes" in result.reply


def test_recurrencia_sobrevive_a_la_aclaracion(monkeypatch, user):
    """'todos los meses el 5' sin hora: pide la hora y conserva la recurrencia."""
    _mock_intent(
        monkeypatch,
        intent="create_reminder",
        task="pagar el computador",
        datetime_text="el 5",
        recurrence="monthly",
        needs_clarification=True,
    )
    result = task_service.process_message(
        db=None, user=user, text="recuérdame pagar el computador todos los meses el 5"
    )
    assert result.task is None  # pidió la hora
    pending = pending_store.get_pending(user.telegram_user_id)
    assert pending is not None
    assert pending.recurrence == "monthly"
    assert pending.date_text == "el 5"

    result = task_service.process_message(db=None, user=user, text="10 am")
    assert result.task is not None
    assert result.task.recurrence == "monthly"
    due_local = result.task.due_at.astimezone(LOCAL_TZ)
    assert due_local.day == 5
    assert due_local.hour == 10


def test_recurrencia_invalida_se_descarta(monkeypatch, user):
    _mock_intent(
        monkeypatch,
        intent="create_reminder",
        task="regar las plantas",
        datetime_text="mañana a las 9",
        recurrence="quincenal",  # no soportada -> se crea sin recurrencia
    )
    result = task_service.process_message(db=None, user=user, text="riega todo quincenal")
    assert result.task is not None
    assert result.task.recurrence is None

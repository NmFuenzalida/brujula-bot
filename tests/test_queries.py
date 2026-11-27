"""Tests de consultas naturales (list_tasks, query_expenses) y rate limiter."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from app.schemas.parsed_intent import ParsedIntent
from app.services import rate_limiter, task_service

TZ = "America/Santiago"


@pytest.fixture
def user():
    return SimpleNamespace(id=1, telegram_user_id=777, timezone=TZ)


def _mock_intent(monkeypatch, **kwargs):
    intent = ParsedIntent(**kwargs)
    monkeypatch.setattr(task_service, "parse_message", lambda text: intent)


def _fake_task(title="pagar la luz", hours=2):
    return SimpleNamespace(
        title=title, due_at=datetime.now(UTC) + timedelta(hours=hours), recurrence=None
    )


def test_consulta_pendientes(monkeypatch, user):
    _mock_intent(monkeypatch, intent="list_tasks", scope="all")
    monkeypatch.setattr(
        task_service.task_repository, "get_pending_tasks", lambda db, user_id: [_fake_task()]
    )
    result = task_service.process_message(db=None, user=user, text="¿qué tengo pendiente?")
    assert "pagar la luz" in result.reply


def test_consulta_manana_vacia(monkeypatch, user):
    _mock_intent(monkeypatch, intent="list_tasks", scope="tomorrow")
    monkeypatch.setattr(
        task_service.task_repository,
        "get_tasks_for_day",
        lambda db, user_id, user_tz, day_offset: [],
    )
    result = task_service.process_message(db=None, user=user, text="¿qué tengo mañana?")
    assert "mañana" in result.reply.lower()


def test_consulta_scope_invalido_cae_en_all(monkeypatch, user):
    _mock_intent(monkeypatch, intent="list_tasks", scope="next_year")
    monkeypatch.setattr(task_service.task_repository, "get_pending_tasks", lambda db, user_id: [])
    result = task_service.process_message(db=None, user=user, text="¿qué tengo?")
    assert "pendientes" in result.reply.lower()


def test_consulta_gastos(monkeypatch, user):
    _mock_intent(monkeypatch, intent="query_expenses")
    from app.services import expense_service

    monkeypatch.setattr(expense_service, "get_current_week_expenses", lambda db, user: [])
    result = task_service.process_message(db=None, user=user, text="¿cuánto he gastado?")
    assert "gastos" in result.reply.lower()


# --- Rate limiter ---


def test_rate_limiter_bloquea_y_libera(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "max_messages_per_minute", 3)
    rate_limiter._hits.clear()

    user_id = 12345
    assert all(rate_limiter.allow(user_id) for _ in range(3))
    assert rate_limiter.allow(user_id) is False  # cuarta en la misma ventana

    # Otro usuario no se ve afectado
    assert rate_limiter.allow(99999) is True

    # Pasada la ventana, vuelve a permitir
    old = rate_limiter._hits[user_id]
    old.clear()
    old.extend([-1000.0, -1000.0, -1000.0])  # timestamps muy antiguos en reloj monotónico
    assert rate_limiter.allow(user_id) is True

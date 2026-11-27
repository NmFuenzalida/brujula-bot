"""Tests de la insistencia: reenvío de recordatorios ignorados y textos.

_get_due_tasks es una consulta SQLAlchemy real, así que aquí se usa una base
SQLite en memoria (las pruebas conversacionales usan mocks; esta necesita la BD).
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.config import settings
from app.database import Base
from app.models.task import Task, TaskStatus
from app.models.user import User
from app.services import reminder_service
from app.services.reminder_service import _get_due_tasks, _reminder_text


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()


def _make_task(db, **kwargs) -> Task:
    defaults = dict(
        user_id=1,
        title="llamar al dentista",
        due_at=datetime.now(UTC) - timedelta(minutes=1),  # ya vencida
        status=TaskStatus.pending,
        notify_count=0,
        last_notified_at=None,
    )
    defaults.update(kwargs)
    task = Task(**defaults)
    db.add(task)
    db.commit()
    db.refresh(task)
    return task


def test_primer_aviso_se_envia(db):
    task = _make_task(db)
    now = datetime.now(UTC)
    assert task in _get_due_tasks(db, now)


def test_no_reenvia_antes_del_intervalo(db):
    # Vencida hace rato y notificada hace 1 min: aún no toca insistir (def. 30 min).
    task = _make_task(
        db,
        due_at=datetime.now(UTC) - timedelta(hours=2),
        notify_count=1,
        last_notified_at=datetime.now(UTC) - timedelta(minutes=1),
    )
    assert task not in _get_due_tasks(db, datetime.now(UTC))


def test_reenvia_pasado_el_intervalo(db):
    minutos = settings.reminder_renotify_minutes + 1
    task = _make_task(
        db,
        due_at=datetime.now(UTC) - timedelta(hours=2),
        notify_count=1,
        last_notified_at=datetime.now(UTC) - timedelta(minutes=minutos),
    )
    assert task in _get_due_tasks(db, datetime.now(UTC))


def test_deja_de_insistir_tras_el_maximo(db):
    # notify_count incluye el primer aviso: tope total = max_renotifications + 1.
    tope = settings.reminder_max_renotifications + 1
    task = _make_task(
        db,
        notify_count=tope,
        last_notified_at=datetime.now(UTC) - timedelta(hours=5),
    )
    assert task not in _get_due_tasks(db, datetime.now(UTC))


def test_completada_o_cancelada_no_se_reenvia(db):
    cancelada = _make_task(db, status=TaskStatus.cancelled)
    completada = _make_task(db, status=TaskStatus.completed)
    due = _get_due_tasks(db, datetime.now(UTC))
    assert cancelada not in due
    assert completada not in due


def test_texto_varia_entre_primer_aviso_y_reenvio():
    base = SimpleNamespace(title="pagar la luz")
    primero = _reminder_text(SimpleNamespace(**vars(base), notify_count=0), "10:00")
    assert "🔔 Recordatorio" in primero
    assert "Sigue pendiente" not in primero

    reenvio = _reminder_text(SimpleNamespace(**vars(base), notify_count=1), "10:00")
    assert "Sigue pendiente" in reenvio


def test_texto_ultimo_aviso_avisa_que_no_insistira_mas(monkeypatch):
    monkeypatch.setattr(reminder_service.settings, "reminder_max_renotifications", 3)
    # El 4.º envío (notify_count previo = 3) es el último permitido.
    ultimo = _reminder_text(SimpleNamespace(title="x", notify_count=3), "10:00")
    assert "último aviso" in ultimo
    assert "/pendientes" in ultimo


# --- Posponer reinicia la insistencia ---


def test_posponer_minutos_reinicia_notify_count(db, monkeypatch):
    from app.bot import handlers

    db.add(User(id=1, telegram_user_id=1, telegram_chat_id=1, first_name="Tester"))
    db.commit()
    task = _make_task(db, notify_count=2, last_notified_at=datetime.now(UTC))

    monkeypatch.setattr(handlers.settings, "postpone_options_minutes", [15, 60, 180])
    before = task.due_at
    resp = handlers._handle_postpone(db, task, "60")

    assert task.notify_count == 0  # vuelve a tener su ciclo completo de insistencia
    assert task.last_notified_at is None
    assert task.due_at == before + timedelta(minutes=60)
    assert "te aviso de nuevo" in resp.lower()


def test_posponer_opcion_no_permitida_se_rechaza(db, monkeypatch):
    from app.bot import handlers

    task = _make_task(db, notify_count=2)
    monkeypatch.setattr(handlers.settings, "postpone_options_minutes", [15, 60, 180])
    resp = handlers._handle_postpone(db, task, "999")  # no está en la lista

    assert task.notify_count == 2  # no se tocó
    assert "disponible" in resp.lower()

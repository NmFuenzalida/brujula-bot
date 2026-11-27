"""Un solo mensaje accionable por tarea.

Cubre el reemplazo del aviso anterior, el fallback cuando Telegram no deja
borrar, y el cierre del mensaje vigente desde los callbacks.
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.bot import handlers
from app.database import Base
from app.models.task import Task, TaskStatus
from app.models.user import User
from app.services import reminder_service

CHAT_ID = 5555


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    session.add(
        User(id=1, telegram_user_id=1, telegram_chat_id=CHAT_ID, first_name="Tester")
    )
    session.commit()
    try:
        yield session
    finally:
        session.close()


def _make_task(db, **kwargs) -> Task:
    defaults = dict(
        user_id=1,
        title="tomar remedio",
        due_at=datetime.now(UTC) - timedelta(minutes=1),
        status=TaskStatus.pending,
        notify_count=0,
        last_notified_at=None,
        last_reminder_message_id=None,
    )
    defaults.update(kwargs)
    task = Task(**defaults)
    db.add(task)
    db.commit()
    task = _reload(db, task.id)
    return task


class FakeBot:
    """Bot mínimo de Telegram: registra envíos, borrados y ediciones."""

    def __init__(self, next_message_id=1000, delete_fails=False, edit_fails=False):
        self.next_message_id = next_message_id
        self.delete_fails = delete_fails
        self.edit_fails = edit_fails
        self.sent = []
        self.deleted = []
        self.markup_cleared = []

    async def send_message(self, chat_id, text, reply_markup=None):
        self.next_message_id += 1
        self.sent.append(SimpleNamespace(chat_id=chat_id, text=text, markup=reply_markup))
        return SimpleNamespace(message_id=self.next_message_id)

    async def delete_message(self, chat_id, message_id):
        if self.delete_fails:
            raise RuntimeError("message can't be deleted")
        self.deleted.append(message_id)

    async def edit_message_reply_markup(self, chat_id, message_id, reply_markup=None):
        if self.edit_fails:
            raise RuntimeError("message to edit not found")
        self.markup_cleared.append((message_id, reply_markup))


# --- Envío / insistencia ---


async def test_primer_aviso_guarda_el_id_del_mensaje(db):
    task = _make_task(db)
    bot = FakeBot()

    assert await reminder_service._send_reminder(bot, db, task) is True

    assert task.last_reminder_message_id == bot.next_message_id
    assert task.notify_count == 1
    assert not bot.deleted  # no había aviso anterior


async def test_insistencia_envia_primero_y_borra_el_anterior(db):
    task = _make_task(db, notify_count=1, last_reminder_message_id=777)
    bot = FakeBot()

    assert await reminder_service._send_reminder(bot, db, task) is True

    assert bot.deleted == [777]  # el viejo se cerró
    assert task.last_reminder_message_id == bot.next_message_id  # y quedó el nuevo
    assert task.notify_count == 2


async def test_si_falla_el_envio_conserva_el_mensaje_anterior(db):
    task = _make_task(db, notify_count=1, last_reminder_message_id=777)
    bot = FakeBot()

    async def boom(**kwargs):
        raise RuntimeError("Telegram caído")

    bot.send_message = boom

    assert await reminder_service._send_reminder(bot, db, task) is False
    assert task.last_reminder_message_id == 777  # no se perdió el aviso vigente
    assert task.notify_count == 1
    assert not bot.deleted


async def test_si_no_puede_borrar_al_menos_quita_el_teclado(db):
    task = _make_task(db, notify_count=1, last_reminder_message_id=777)
    bot = FakeBot(delete_fails=True)

    await reminder_service._send_reminder(bot, db, task)

    assert bot.markup_cleared == [(777, None)]


async def test_cerrar_mensaje_nunca_lanza(db):
    bot = FakeBot(delete_fails=True, edit_fails=True)
    await reminder_service.close_reminder_message(bot, CHAT_ID, 777)  # no revienta
    await reminder_service.close_reminder_message(bot, CHAT_ID, None)  # sin id, no hace nada
    assert not bot.deleted


# --- Callbacks ---


def _reload(db, task_id: int) -> Task:
    """button_callback cierra su sesión: hay que releer la tarea desde la BD."""
    return db.query(Task).filter(Task.id == task_id).first()


class FakeJobQueue:
    def get_jobs_by_name(self, name):
        return ()

    def run_once(self, callback, when, data, name, job_kwargs=None):
        return None


def _fake_callback(db, monkeypatch, data: str, message_id: int, bot: FakeBot):
    """Update de callback con el mensaje `message_id` como origen del click."""
    monkeypatch.setattr(handlers, "SessionLocal", lambda: db)
    edits = []

    async def edit_message_text(text):
        edits.append(text)

    query = SimpleNamespace(
        data=data,
        answer=_noop,
        edit_message_text=edit_message_text,
        message=SimpleNamespace(message_id=message_id, chat_id=CHAT_ID),
    )
    update = SimpleNamespace(effective_user=SimpleNamespace(id=1), callback_query=query)
    context = SimpleNamespace(bot=bot, job_queue=FakeJobQueue())
    return update, context, edits


async def _noop(*args, **kwargs):
    return None


async def test_completar_cierra_el_mensaje_vigente_de_otro_callback(db, monkeypatch):
    """El usuario toca un botón viejo: el aviso vigente también queda cerrado."""
    task_id = _make_task(db, last_reminder_message_id=900).id
    bot = FakeBot()
    update, context, edits = _fake_callback(db, monkeypatch, f"complete:{task_id}", 800, bot)

    await handlers.button_callback(update, context)

    assert bot.deleted == [900]  # el aviso vigente, distinto del que tocó
    task = _reload(db, task_id)
    assert task.last_reminder_message_id is None
    assert task.status == TaskStatus.completed
    assert "completada" in edits[0]


async def test_completar_desde_el_mensaje_vigente_no_lo_borra(db, monkeypatch):
    """El edit del propio callback ya le quita los botones: borrarlo sería peor UX."""
    task_id = _make_task(db, last_reminder_message_id=900).id
    bot = FakeBot()
    update, context, edits = _fake_callback(db, monkeypatch, f"complete:{task_id}", 900, bot)

    await handlers.button_callback(update, context)

    assert not bot.deleted
    task = _reload(db, task_id)
    assert task.last_reminder_message_id is None


async def test_cancelar_limpia_el_mensaje_vigente(db, monkeypatch):
    task_id = _make_task(db, last_reminder_message_id=900).id
    bot = FakeBot()
    update, context, _ = _fake_callback(db, monkeypatch, f"cancel:{task_id}", 800, bot)

    await handlers.button_callback(update, context)

    assert bot.deleted == [900]
    task = _reload(db, task_id)
    assert task.last_reminder_message_id is None
    assert task.status == TaskStatus.cancelled


async def test_posponer_limpia_el_mensaje_vigente(db, monkeypatch):
    task_id = _make_task(db, last_reminder_message_id=900).id
    bot = FakeBot()
    monkeypatch.setattr(handlers.settings, "postpone_options_minutes", [15, 60, 180])
    update, context, _ = _fake_callback(db, monkeypatch, f"postpone:60:{task_id}", 800, bot)

    await handlers.button_callback(update, context)

    assert bot.deleted == [900]
    task = _reload(db, task_id)
    assert task.last_reminder_message_id is None


async def test_posponer_invalido_no_toca_el_mensaje_vigente(db, monkeypatch):
    task_id = _make_task(db, last_reminder_message_id=900).id
    bot = FakeBot()
    monkeypatch.setattr(handlers.settings, "postpone_options_minutes", [15, 60, 180])
    update, context, _ = _fake_callback(db, monkeypatch, f"postpone:999:{task_id}", 800, bot)

    await handlers.button_callback(update, context)

    assert not bot.deleted
    task = _reload(db, task_id)
    assert task.last_reminder_message_id == 900


async def test_recurrencia_avanza_y_limpia_el_mensaje_vigente(db, monkeypatch):
    task_id = _make_task(db, recurrence="daily", last_reminder_message_id=900).id
    bot = FakeBot()
    update, context, edits = _fake_callback(db, monkeypatch, f"complete:{task_id}", 800, bot)

    await handlers.button_callback(update, context)

    assert bot.deleted == [900]
    task = _reload(db, task_id)
    assert task.status == TaskStatus.pending  # la serie sigue viva
    assert task.last_reminder_message_id is None
    assert task.notify_count == 0
    assert "Próximo recordatorio" in edits[0]

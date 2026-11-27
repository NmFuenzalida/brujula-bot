"""Tests de la whitelist (access) y del event log (emit a prueba de fallos)."""

import asyncio
from types import SimpleNamespace

from app.bot import access
from app.config import settings
from app.services import event_log

# --- Whitelist ---


def test_allowed_ids_parsea_con_espacios_y_basura(monkeypatch):
    monkeypatch.setattr(settings, "allowed_user_ids", " 111, 222 ,abc,, 333")
    assert access.allowed_ids() == {111, 222, 333}


def test_whitelist_vacia_permite_a_todos(monkeypatch):
    monkeypatch.setattr(settings, "allowed_user_ids", "")
    assert access.is_allowed(999) is True
    assert access.is_allowed(None) is True


def test_whitelist_configurada_solo_permite_listados(monkeypatch):
    monkeypatch.setattr(settings, "allowed_user_ids", "111,222")
    assert access.is_allowed(111) is True
    assert access.is_allowed(999) is False
    assert access.is_allowed(None) is False


def _fake_update(user_id):
    replies = []

    async def reply_text(text, **kwargs):
        replies.append(text)

    update = SimpleNamespace(
        effective_user=SimpleNamespace(id=user_id),
        callback_query=None,
        message=SimpleNamespace(reply_text=reply_text),
    )
    return update, replies


def test_restricted_bloquea_no_listados(monkeypatch):
    monkeypatch.setattr(settings, "allowed_user_ids", "111")
    called = []

    @access.restricted
    async def handler(update, context):
        called.append(True)

    update, replies = _fake_update(999)
    asyncio.run(handler(update, None))
    assert not called  # el handler real nunca corrió
    assert replies and "privado" in replies[0]
    assert "999" in replies[0]  # le muestra su ID para pedir acceso


def test_restricted_deja_pasar_a_listados(monkeypatch):
    monkeypatch.setattr(settings, "allowed_user_ids", "111")
    called = []

    @access.restricted
    async def handler(update, context):
        called.append(True)

    update, replies = _fake_update(111)
    asyncio.run(handler(update, None))
    assert called
    assert not replies


# --- Event log ---


def test_emit_registra_evento(monkeypatch):
    captured = {}

    def fake_create(db, event_type, user_id=None, payload=None):
        captured.update(event_type=event_type, user_id=user_id, payload=payload)

    monkeypatch.setattr(event_log.event_repository, "create_event", fake_create)
    event_log.emit("fake-db", "reminder_created", 7, task_id=42, recurrence="monthly")
    assert captured["event_type"] == "reminder_created"
    assert captured["user_id"] == 7
    assert captured["payload"] == {"task_id": 42, "recurrence": "monthly"}


def test_emit_nunca_lanza(monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("DB caída")

    monkeypatch.setattr(event_log.event_repository, "create_event", boom)
    # Ni el fallo del insert ni el del rollback deben propagarse
    event_log.emit(None, "intent_detected", 1, intent="chitchat")


def test_emit_sin_payload_guarda_none(monkeypatch):
    captured = {}

    def fake_create(db, event_type, user_id=None, payload=None):
        captured["payload"] = payload

    monkeypatch.setattr(event_log.event_repository, "create_event", fake_create)
    event_log.emit("fake-db", "pending_cancelled", 1)
    assert captured["payload"] is None

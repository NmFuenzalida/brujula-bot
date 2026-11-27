"""Tests del pipeline de voz: descarga, transcripción y procesamiento.

Sin red (Telegram y Whisper falsos) y sin DB (sesión y repositorio falsos).
Regresión del 26/08/2026: una ráfaga de Bad Gateway dejó un audio sin respuesta.
"""

import threading
from types import SimpleNamespace

import pytest
from telegram.error import NetworkError, TimedOut

from app.bot import handlers
from app.config import settings
from app.services import rate_limiter, task_service


class _FakeFile:
    """El File que devuelve voice.get_file(): solo sabe entregar bytes o fallar."""

    def __init__(self, download_errors: list[Exception]):
        self._download_errors = download_errors

    async def download_as_bytearray(self):
        if self._download_errors:
            raise self._download_errors.pop(0)
        return bytearray(b"OggS-audio-falso")


class _FakeVoice:
    def __init__(self, duration=3, get_file_errors=None, download_errors=None):
        self.duration = duration
        self._get_file_errors = list(get_file_errors or [])
        self._download_errors = list(download_errors or [])
        self.get_file_calls = 0

    async def get_file(self):
        self.get_file_calls += 1
        if self._get_file_errors:
            raise self._get_file_errors.pop(0)
        return _FakeFile(self._download_errors)


class _FakeMessage:
    def __init__(self, voice):
        self.voice = voice
        self.replies: list[str] = []

    async def reply_text(self, text, **kwargs):
        self.replies.append(text)


def _update(voice, user_id=999):
    message = _FakeMessage(voice)
    return SimpleNamespace(
        message=message,
        effective_user=SimpleNamespace(id=user_id, first_name="Nico", username="nico"),
        effective_chat=SimpleNamespace(id=user_id),
        callback_query=None,
    )


@pytest.fixture(autouse=True)
def _no_whitelist_ni_rate_limit(monkeypatch):
    """El bot de producción tiene whitelist; los tests corren con el bot abierto."""
    monkeypatch.setattr(settings, "allowed_user_ids", "")
    rate_limiter._hits.clear()
    yield
    rate_limiter._hits.clear()


@pytest.fixture(autouse=True)
def _no_db(monkeypatch):
    """Sesión y usuario falsos: el pipeline de voz no debe tocar Postgres aquí."""
    monkeypatch.setattr(handlers, "SessionLocal", lambda: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(
        handlers,
        "get_or_create_user",
        lambda **kw: (SimpleNamespace(id=1, timezone="America/Santiago"), False),
    )


@pytest.fixture
def eventos(monkeypatch):
    registrados: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        handlers.event_log,
        "emit",
        lambda db, event_type, user_id=None, **payload: registrados.append((event_type, payload)),
    )
    return registrados


@pytest.fixture
def whisper(monkeypatch):
    """Cuenta las llamadas a Whisper: nunca debe transcribirse dos veces."""
    llamadas: list[bytes] = []

    def fake_transcribe(audio, filename="voice.ogg"):
        llamadas.append(audio)
        return "recuérdame comprar pan mañana a las 10"

    monkeypatch.setattr(handlers, "transcribe_audio", fake_transcribe)
    return llamadas


@pytest.fixture(autouse=True)
def _sin_espera(monkeypatch):
    monkeypatch.setattr(handlers, "VOICE_DOWNLOAD_RETRY_WAIT_S", 0)


@pytest.fixture(autouse=True)
def _proceso_de_texto(monkeypatch):
    monkeypatch.setattr(
        handlers,
        "_process_text",
        lambda db, user, text: task_service.MessageResult(reply="✅ Recordatorio creado"),
    )


_CONTEXT = SimpleNamespace(job_queue=None)


async def test_audio_correcto_sigue_el_pipeline_normal(whisper, eventos):
    voice = _FakeVoice()
    update = _update(voice)

    await handlers.voice_handler(update, _CONTEXT)

    assert len(whisper) == 1
    assert update.message.replies == ['🎤 Escuché: "recuérdame comprar pan mañana a las 10"\n\n✅ Recordatorio creado']
    tipos = [tipo for tipo, _ in eventos]
    assert tipos == ["voice_received", "voice_transcribed"]


async def test_voice_received_se_registra_al_entrar(whisper, eventos):
    """El audio queda registrado aunque después falle todo: /uso no puede mostrar 0."""
    voice = _FakeVoice(get_file_errors=[NetworkError("Bad Gateway")] * 3)
    update = _update(voice)

    await handlers.voice_handler(update, _CONTEXT)

    tipo, payload = eventos[0]
    assert tipo == "voice_received"
    assert payload == {"duration_s": 3}
    # Solo metadatos: nunca el audio ni su transcripción.
    assert set(payload) == {"duration_s"}


async def test_get_file_con_network_error_responde_al_usuario(whisper, eventos):
    voice = _FakeVoice(get_file_errors=[NetworkError("Bad Gateway")] * 3)
    update = _update(voice)

    await handlers.voice_handler(update, _CONTEXT)

    assert update.message.replies == [handlers.VOICE_DOWNLOAD_FAILED_REPLY]
    assert voice.get_file_calls == handlers.VOICE_DOWNLOAD_RETRIES + 1
    assert whisper == []  # sin bytes no se llama a Whisper


async def test_descarga_con_network_error_responde_al_usuario(whisper):
    voice = _FakeVoice(download_errors=[TimedOut()] * 3)
    update = _update(voice)

    await handlers.voice_handler(update, _CONTEXT)

    assert update.message.replies == [handlers.VOICE_DOWNLOAD_FAILED_REPLY]
    assert whisper == []


async def test_se_recupera_despues_de_un_reintento(whisper):
    """Un Bad Gateway aislado no puede costar el audio."""
    voice = _FakeVoice(get_file_errors=[NetworkError("Bad Gateway")])
    update = _update(voice)

    await handlers.voice_handler(update, _CONTEXT)

    assert voice.get_file_calls == 2
    assert len(whisper) == 1
    assert "Escuché" in update.message.replies[0]


async def test_no_reintenta_indefinidamente(whisper):
    voice = _FakeVoice(get_file_errors=[NetworkError("Bad Gateway")] * 50)
    update = _update(voice)

    await handlers.voice_handler(update, _CONTEXT)

    assert voice.get_file_calls == 3  # 1 intento + 2 reintentos, y se rinde


async def test_error_de_groq_conserva_su_mensaje(monkeypatch, whisper):
    """El manejo de LLMError no cambió: mensaje propio, distinto al de red."""
    from app.services.llm_client import LLMError

    def boom(audio, filename="voice.ogg"):
        whisper.append(audio)
        raise LLMError("Whisper HTTP 429", status=429)

    monkeypatch.setattr(handlers, "transcribe_audio", boom)
    update = _update(_FakeVoice())

    await handlers.voice_handler(update, _CONTEXT)

    assert len(whisper) == 1
    assert "transcribir" in update.message.replies[0]


async def test_transcripcion_vacia_pide_repetir(monkeypatch, whisper):
    monkeypatch.setattr(handlers, "transcribe_audio", lambda audio, filename="voice.ogg": "")
    update = _update(_FakeVoice())

    await handlers.voice_handler(update, _CONTEXT)

    assert "No escuché nada" in update.message.replies[0]


async def test_whisper_corre_fuera_del_event_loop(monkeypatch, whisper):
    """transcribe_audio es bloqueante (httpx síncrono): debe ir por asyncio.to_thread."""
    hilos: list[str] = []

    def fake_transcribe(audio, filename="voice.ogg"):
        hilos.append(threading.current_thread().name)
        return "hola"

    monkeypatch.setattr(handlers, "transcribe_audio", fake_transcribe)
    update = _update(_FakeVoice())

    await handlers.voice_handler(update, _CONTEXT)

    assert hilos and hilos[0] != threading.current_thread().name

"""Cliente Groq. Una sola llamada por mensaje, errores tipados, sin exponer secretos."""

import json
import logging
import urllib.error
import urllib.request

from app.services import usage_tracker

logger = logging.getLogger(__name__)

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
GROQ_TRANSCRIPTION_URL = "https://api.groq.com/openai/v1/audio/transcriptions"

# Cloudflare delante de Groq rechaza el User-Agent por defecto de urllib (403 code 1010).
_USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"


class LLMError(Exception):
    """Fallo controlado del LLM. status=None si fue red/timeout/parse."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def call_groq(system_prompt: str, user_message: str) -> str:
    """Devuelve el texto crudo de la respuesta. Lanza LLMError ante cualquier fallo.

    No hay fallback silencioso: el caller decide qué hacer con el error.
    """
    from app.config import settings

    if not settings.groq_api_key:
        raise LLMError("GROQ_API_KEY no configurada", status=None)

    payload = {
        "model": settings.groq_model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_message},
        ],
        "temperature": 0,
        # Los modelos de razonamiento gastan tokens antes del JSON; con 200 el JSON
        # sale truncado y Groq responde 400 json_validate_failed.
        "max_tokens": 1200,
        "response_format": {"type": "json_object"},
    }
    if settings.groq_reasoning_effort:
        payload["reasoning_effort"] = settings.groq_reasoning_effort
    body = json.dumps(payload).encode()

    req = urllib.request.Request(
        GROQ_URL,
        method="POST",
        data=body,
        headers={
            "content-type": "application/json",
            "authorization": f"Bearer {settings.groq_api_key}",
            "user-agent": _USER_AGENT,
        },
    )

    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            result = json.loads(resp.read())
    except urllib.error.HTTPError as e:
        # 401 key inválida, 404 modelo inexistente, 429 rate limit, 5xx Groq caído
        logger.warning("event=groq_http_error status=%s model=%s", e.code, settings.groq_model)
        raise LLMError(f"Groq HTTP {e.code}", status=e.code) from e
    except (urllib.error.URLError, TimeoutError) as e:
        logger.warning("event=groq_network_error detail=%s", type(e).__name__)
        raise LLMError("Groq no disponible (red/timeout)", status=None) from e
    except (ValueError, json.JSONDecodeError) as e:
        logger.warning("event=groq_decode_error detail=%s", type(e).__name__)
        raise LLMError("Respuesta Groq ilegible", status=None) from e

    # Contabilidad para /uso. usage puede faltar; en ese caso suma 0 tokens.
    tokens = 0
    if isinstance(result.get("usage"), dict):
        tokens = int(result["usage"].get("total_tokens") or 0)
    usage_tracker.record_llm_call(tokens=tokens)

    try:
        return result["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as e:
        logger.warning("event=groq_shape_error")
        raise LLMError("Estructura de respuesta Groq inesperada", status=None) from e


def transcribe_audio(audio: bytes, filename: str = "voice.ogg") -> str:
    """Transcribe un audio con Whisper de Groq. Lanza LLMError ante cualquier fallo.

    Usa httpx (dependencia garantizada por python-telegram-bot) para el multipart.
    """
    import httpx

    from app.config import settings

    if not settings.groq_api_key:
        raise LLMError("GROQ_API_KEY no configurada", status=None)

    try:
        response = httpx.post(
            GROQ_TRANSCRIPTION_URL,
            headers={
                "authorization": f"Bearer {settings.groq_api_key}",
                "user-agent": _USER_AGENT,
            },
            data={
                "model": settings.groq_whisper_model,
                "language": "es",
                "response_format": "json",
            },
            files={"file": (filename, audio, "audio/ogg")},
            timeout=30,
        )
    except httpx.HTTPError as e:
        logger.warning("event=whisper_network_error detail=%s", type(e).__name__)
        raise LLMError("Whisper no disponible (red/timeout)", status=None) from e

    if response.status_code != 200:
        logger.warning(
            "event=whisper_http_error status=%s model=%s",
            response.status_code,
            settings.groq_whisper_model,
        )
        raise LLMError(f"Whisper HTTP {response.status_code}", status=response.status_code) from None

    usage_tracker.record_transcription()

    try:
        text = response.json()["text"]
    except (KeyError, ValueError) as e:
        logger.warning("event=whisper_shape_error")
        raise LLMError("Estructura de respuesta Whisper inesperada", status=None) from e

    return (text or "").strip()

"""Contadores de uso del LLM y Whisper, en memoria.

Groq no expone un endpoint de cuota para el free tier, así que llevamos la
cuenta localmente. Los contadores se reinician al cambiar el día (zona del bot)
y al reiniciar el proceso — el comando /uso lo indica como aproximado.
"""

from dataclasses import dataclass, field
from datetime import date


@dataclass
class _DayCounters:
    day: date = field(default_factory=date.today)
    llm_requests: int = 0
    llm_tokens: int = 0
    whisper_requests: int = 0


_counters = _DayCounters()


def _rollover() -> None:
    global _counters
    today = date.today()
    if _counters.day != today:
        _counters = _DayCounters(day=today)


def record_llm_call(tokens: int = 0) -> None:
    _rollover()
    _counters.llm_requests += 1
    _counters.llm_tokens += max(tokens, 0)


def record_transcription() -> None:
    _rollover()
    _counters.whisper_requests += 1


def get_today_stats() -> dict[str, int]:
    _rollover()
    return {
        "llm_requests": _counters.llm_requests,
        "llm_tokens": _counters.llm_tokens,
        "whisper_requests": _counters.whisper_requests,
    }

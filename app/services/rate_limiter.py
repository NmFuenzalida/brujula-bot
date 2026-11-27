"""Rate limit por usuario, en memoria (ventana deslizante de 60 segundos).

Protege la cuota del free tier de Groq: cada mensaje libre o audio dispara
al menos una llamada LLM. Los comandos (/pendientes, /uso, etc.) no pasan
por aquí porque no consumen tokens.
"""

import time
from collections import defaultdict, deque

from app.config import settings

_WINDOW_SECONDS = 60

# telegram_user_id -> timestamps de mensajes recientes
_hits: dict[int, deque[float]] = defaultdict(deque)


def allow(user_id: int) -> bool:
    """True si el usuario puede procesar otro mensaje; registra el intento si es así."""
    now = time.monotonic()
    window = _hits[user_id]
    while window and now - window[0] > _WINDOW_SECONDS:
        window.popleft()
    if len(window) >= settings.max_messages_per_minute:
        return False
    window.append(now)
    return True

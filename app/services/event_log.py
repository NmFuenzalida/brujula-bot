"""Event log analítico: persiste eventos de uso en la tabla events.

Principios:
- emit() NUNCA lanza: un fallo de instrumentación no puede romper el flujo del bot.
- Nunca se guarda el texto del mensaje del usuario, solo metadatos
  (intent, largos, ids, montos, categorías) — privacidad por diseño.
- Reutiliza la sesión del flujo que lo llama; no abre conexiones propias.
"""

import contextlib
import logging

from app.repositories import event_repository

logger = logging.getLogger(__name__)


def emit(db, event_type: str, user_id: int | None = None, **payload) -> None:
    """Registra un evento. Silencioso ante cualquier fallo (solo deja un warning)."""
    try:
        event_repository.create_event(
            db, event_type=event_type, user_id=user_id, payload=payload or None
        )
    except Exception:
        logger.warning("event=event_log_failed type=%s", event_type)
        with contextlib.suppress(Exception):
            db.rollback()

"""Estado conversacional pendiente, en memoria.

Suficiente para producción con numReplicas=1 (un solo proceso de polling).
Si en el futuro hay múltiples instancias, migrar a Redis/PostgreSQL con la misma interfaz.
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from app.config import settings


@dataclass
class PendingAction:
    task: str
    expires_at: datetime
    # Texto temporal que el usuario ya dio pero sin hora ("próximo lunes").
    # Se combina con la hora que responda después.
    date_text: str | None = None
    # Recurrencia detectada en el mensaje original ("todos los meses" -> monthly).
    recurrence: str | None = None
    missing_fields: list[str] = field(default_factory=lambda: ["scheduled_at"])

    def is_expired(self) -> bool:
        return datetime.now(UTC) >= self.expires_at


# telegram_user_id -> PendingAction
_STORE: dict[int, PendingAction] = {}


def set_pending(
    user_id: int,
    task: str,
    date_text: str | None = None,
    recurrence: str | None = None,
) -> None:
    ttl = timedelta(minutes=settings.pending_action_ttl_minutes)
    _STORE[user_id] = PendingAction(
        task=task,
        expires_at=datetime.now(UTC) + ttl,
        date_text=date_text,
        recurrence=recurrence,
    )


def get_pending(user_id: int) -> PendingAction | None:
    """Devuelve la acción pendiente vigente, o None si no hay o expiró."""
    pending = _STORE.get(user_id)
    if pending is None:
        return None
    if pending.is_expired():
        _STORE.pop(user_id, None)
        return None
    return pending


def clear_pending(user_id: int) -> None:
    _STORE.pop(user_id, None)

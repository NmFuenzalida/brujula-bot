from datetime import datetime

from sqlalchemy import JSON, BigInteger, DateTime, Integer, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base

# JSONB en Postgres (lo que crea la migración); JSON genérico en otros
# dialectos para que los tests con SQLite puedan crear la tabla.
_PAYLOAD_TYPE = JSON().with_variant(JSONB(), "postgresql")


class Event(Base):
    """Event log analítico, append-only.

    Sin relación ORM con User a propósito: es una tabla de análisis, no de
    negocio. El payload nunca guarda el texto del mensaje del usuario —
    solo metadatos (intent, largos, ids, montos) por privacidad.
    """

    __tablename__ = "events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    event_type: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[dict | None] = mapped_column(_PAYLOAD_TYPE, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

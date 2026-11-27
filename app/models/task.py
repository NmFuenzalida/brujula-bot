from datetime import UTC, datetime
from enum import StrEnum

from sqlalchemy import BigInteger, DateTime, Enum, ForeignKey, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class TaskStatus(StrEnum):
    pending = "pending"
    completed = "completed"
    cancelled = "cancelled"


class Task(Base):
    __tablename__ = "tasks"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[TaskStatus] = mapped_column(
        Enum(TaskStatus, create_type=False), nullable=False, default=TaskStatus.pending
    )
    # NULL = una sola vez; 'daily' | 'weekly' | 'monthly' = al completar,
    # due_at avanza a la siguiente ocurrencia en vez de marcar completed.
    recurrence: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Evita enviar el mismo recordatorio más de una vez
    last_notified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Cuántas veces se notificó la ocurrencia vigente. Habilita la insistencia:
    # si el usuario no responde, se reenvía hasta un máximo y luego se detiene.
    # Se reinicia a 0 al posponer o avanzar una tarea recurrente (nueva ocurrencia).
    notify_count: Mapped[int] = mapped_column(default=0, nullable=False, server_default="0")
    # Mensaje de recordatorio vigente en Telegram. Solo hay uno por tarea: al
    # insistir se envía el nuevo y se cierra el anterior. NULL = no hay aviso abierto.
    last_reminder_message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=lambda: datetime.now(UTC),
        nullable=False,
    )

    user: Mapped["User"] = relationship("User", back_populates="tasks")  # noqa: F821

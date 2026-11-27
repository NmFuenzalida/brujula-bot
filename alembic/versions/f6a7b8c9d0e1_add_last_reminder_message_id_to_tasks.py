"""add last_reminder_message_id to tasks

Revision ID: f6a7b8c9d0e1
Revises: e5f6a7b8c9d0
Create Date: 2026-08-26 00:00:00.000000

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f6a7b8c9d0e1"
down_revision: str | Sequence[str] | None = "e5f6a7b8c9d0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # ID del único mensaje de recordatorio vigente de la tarea en Telegram.
    # Al insistir se envía el nuevo aviso y se cierra este; NULL = no hay aviso
    # abierto. BIGINT porque el message_id de Telegram no tiene tope documentado.
    op.execute(
        "ALTER TABLE tasks ADD COLUMN IF NOT EXISTS last_reminder_message_id BIGINT"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE tasks DROP COLUMN IF EXISTS last_reminder_message_id")

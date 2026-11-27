"""add recurrence to tasks

Revision ID: b7e8f9a0c1d2
Revises: a1b2c3d4e5f6
Create Date: 2026-06-10 00:00:00.000000

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b7e8f9a0c1d2"
down_revision: str | Sequence[str] | None = "a1b2c3d4e5f6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Recurrencia del recordatorio: NULL (una vez), 'daily', 'weekly' o 'monthly'.
    # Al completar una tarea recurrente, due_at avanza a la siguiente ocurrencia.
    op.execute("ALTER TABLE tasks ADD COLUMN IF NOT EXISTS recurrence TEXT")


def downgrade() -> None:
    op.execute("ALTER TABLE tasks DROP COLUMN IF EXISTS recurrence")

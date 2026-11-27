"""add category to expenses

Revision ID: a1b2c3d4e5f6
Revises: 9c2a4e5d8b11
Create Date: 2026-06-09 00:00:00.000000

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a1b2c3d4e5f6"
down_revision: str | Sequence[str] | None = "9c2a4e5d8b11"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Categoría para análisis y resúmenes por rubro. Nullable: los gastos previos
    # quedan en NULL y el código los trata como "otros".
    op.execute("ALTER TABLE expenses ADD COLUMN IF NOT EXISTS category TEXT")
    op.execute("CREATE INDEX IF NOT EXISTS ix_expenses_user_category ON expenses (user_id, category)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_expenses_user_category")
    op.execute("ALTER TABLE expenses DROP COLUMN IF EXISTS category")

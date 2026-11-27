"""create expenses

Revision ID: 9c2a4e5d8b11
Revises: 7f1f76169080
Create Date: 2026-06-07 00:00:00.000000

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "9c2a4e5d8b11"
down_revision: str | Sequence[str] | None = "7f1f76169080"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS expenses (
            id SERIAL PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id),
            amount INTEGER NOT NULL,
            description TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)
    op.execute("""
        CREATE INDEX IF NOT EXISTS ix_expenses_user_created_at
        ON expenses (user_id, created_at)
    """)


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_expenses_user_created_at")
    op.execute("DROP TABLE IF EXISTS expenses CASCADE")

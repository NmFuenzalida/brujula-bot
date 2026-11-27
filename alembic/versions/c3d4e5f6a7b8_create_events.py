"""create events

Revision ID: c3d4e5f6a7b8
Revises: b7e8f9a0c1d2
Create Date: 2026-06-11 00:00:00.000000

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c3d4e5f6a7b8"
down_revision: str | Sequence[str] | None = "b7e8f9a0c1d2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Event log analítico (append-only). Sin FK a users a propósito: los inserts
    # nunca deben fallar ni bloquear el flujo principal, y los eventos sobreviven
    # aunque se borre un usuario (user_id queda como referencia histórica).
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS events (
            id BIGSERIAL PRIMARY KEY,
            user_id INTEGER,
            event_type TEXT NOT NULL,
            payload JSONB,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS ix_events_type_created ON events (event_type, created_at)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_events_user_created ON events (user_id, created_at)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_events_user_created")
    op.execute("DROP INDEX IF EXISTS ix_events_type_created")
    op.execute("DROP TABLE IF EXISTS events")

"""add weather location to users

Revision ID: e5f6a7b8c9d0
Revises: d4e5f6a7b8c9
Create Date: 2026-06-14 00:00:01.000000

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e5f6a7b8c9d0"
down_revision: str | Sequence[str] | None = "d4e5f6a7b8c9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Ubicación para el clima, fijada por el usuario con /ciudad. NULL = sin clima.
    op.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS weather_lat DOUBLE PRECISION")
    op.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS weather_lon DOUBLE PRECISION")
    op.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS weather_city VARCHAR(128)")


def downgrade() -> None:
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS weather_city")
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS weather_lon")
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS weather_lat")

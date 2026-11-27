"""Exporta y restaura las tablas de la base en formato JSON."""

import json
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import DateTime, MetaData, select
from sqlalchemy.engine import Engine

from app.config import settings

# alembic_version la recrea `alembic upgrade head` antes del restore; no se respalda.
_SKIP_TABLES = {"alembic_version"}


def dump_database(engine: Engine) -> bytes:
    """Vuelca todas las tablas de datos a JSON (UTF-8). default=str serializa
    datetimes, Decimals y enums sin perder el valor."""
    metadata = MetaData()
    metadata.reflect(bind=engine)

    tables: dict[str, list[dict]] = {}
    with engine.connect() as conn:
        for name, table in metadata.tables.items():
            if name in _SKIP_TABLES:
                continue
            rows = conn.execute(select(table)).mappings().all()
            tables[name] = [dict(r) for r in rows]

    payload = {
        "generated_at": datetime.now(ZoneInfo(settings.default_timezone)).isoformat(),
        "tables": tables,
    }
    return json.dumps(payload, default=str, ensure_ascii=False, indent=2).encode("utf-8")


def load_backup(engine: Engine, payload: dict) -> dict[str, int]:
    """Inserta las filas de un respaldo en la base destino (esquema ya creado por
    Alembic). Devuelve filas insertadas por tabla. Pensado para una base recién
    migrada/vacía; si ya tiene datos puede chocar con llaves primarias."""
    metadata = MetaData()
    metadata.reflect(bind=engine)

    counts: dict[str, int] = {}
    with engine.begin() as conn:
        for name, rows in payload["tables"].items():
            table = metadata.tables.get(name)
            if table is None or not rows:
                continue
            # default=str volcó los datetimes como texto ISO; volverlos a datetime
            # para que el driver los inserte en columnas timestamptz sin error.
            dt_cols = [c.name for c in table.columns if isinstance(c.type, DateTime)]
            for row in rows:
                for col in dt_cols:
                    if row.get(col) is not None:
                        row[col] = datetime.fromisoformat(row[col])
            conn.execute(table.insert(), rows)
            counts[name] = len(rows)
    return counts

"""Restaura un respaldo JSON en la base de DATABASE_URL.

Uso:
    1. Crea el esquema en la base destino:  alembic upgrade head
    2. python scripts/restore_backup.py brujula_backup_AAAA-MM-DD_HHMM.json

Pensado para una base recién migrada/vacía; si ya tiene datos puede chocar con
llaves primarias.
"""

import json
import sys

from app.database import engine
from app.services.backup_service import load_backup


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit("Uso: python scripts/restore_backup.py <archivo.json>")

    with open(sys.argv[1], encoding="utf-8") as f:
        payload = json.load(f)

    counts = load_backup(engine, payload)
    for name, n in counts.items():
        print(f"✓ {name}: {n} filas")
    print("Restore completo.")


if __name__ == "__main__":
    main()

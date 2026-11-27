"""Métricas de la base de datos para el comando /uso."""

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models.expense import Expense
from app.models.task import Task
from app.models.user import User


def get_database_size_bytes(db: Session) -> int:
    """Tamaño total de la base de datos actual (Neon lo cuenta contra el free tier)."""
    return db.execute(text("SELECT pg_database_size(current_database())")).scalar() or 0


def get_row_counts(db: Session) -> dict[str, int]:
    return {
        "users": db.query(User).count(),
        "tasks": db.query(Task).count(),
        "expenses": db.query(Expense).count(),
    }

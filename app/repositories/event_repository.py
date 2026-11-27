"""Acceso a datos del event log analítico."""

from datetime import datetime

from sqlalchemy.orm import Session

from app.models.event import Event
from app.models.task import Task, TaskStatus


def create_event(
    db: Session, event_type: str, user_id: int | None = None, payload: dict | None = None
) -> Event:
    event = Event(event_type=event_type, user_id=user_id, payload=payload)
    db.add(event)
    db.commit()
    return event


def get_unlogged_missed_tasks(db: Session, cutoff: datetime) -> list[Task]:
    """Tareas notificadas antes de `cutoff` que siguen pendientes sin acción del
    usuario, y que aún no tienen evento reminder_missed registrado.

    last_notified_at >= due_at asegura que la notificación corresponde al due_at
    vigente (posponer resetea last_notified_at a NULL, así que no aparecen aquí).
    """
    candidates = (
        db.query(Task)
        .filter(
            Task.status == TaskStatus.pending,
            Task.last_notified_at.isnot(None),
            Task.last_notified_at >= Task.due_at,
            Task.last_notified_at <= cutoff,
        )
        .all()
    )
    if not candidates:
        return []

    logged_rows = (
        db.query(Event.payload["task_id"].as_string())
        .filter(Event.event_type == "reminder_missed")
        .all()
    )
    logged_ids = {int(row[0]) for row in logged_rows if row[0] and row[0].isdigit()}
    return [task for task in candidates if task.id not in logged_ids]

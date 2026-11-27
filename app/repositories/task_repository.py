"""Acceso a datos para usuarios y tareas. Toda consulta SQL vive aquí."""

from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.models.task import Task, TaskStatus
from app.models.user import User


def get_user_by_telegram_id(db: Session, telegram_user_id: int) -> User | None:
    return db.query(User).filter(User.telegram_user_id == telegram_user_id).first()


def create_user(
    db: Session,
    telegram_user_id: int,
    telegram_chat_id: int,
    first_name: str,
    username: str | None,
    timezone: str = "America/Santiago",
) -> User:
    user = User(
        telegram_user_id=telegram_user_id,
        telegram_chat_id=telegram_chat_id,
        first_name=first_name,
        username=username,
        timezone=timezone,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def get_or_create_user(
    db: Session,
    telegram_user_id: int,
    telegram_chat_id: int,
    first_name: str,
    username: str | None,
) -> tuple[User, bool]:
    """Devuelve (usuario, created). created=True si se registró ahora."""
    user = get_user_by_telegram_id(db, telegram_user_id)
    if user:
        return user, False
    user = create_user(db, telegram_user_id, telegram_chat_id, first_name, username)
    return user, True


def create_task(
    db: Session, user_id: int, title: str, due_at: datetime, recurrence: str | None = None
) -> Task:
    task = Task(
        user_id=user_id,
        title=title,
        due_at=due_at,
        status=TaskStatus.pending,
        recurrence=recurrence,
    )
    db.add(task)
    db.commit()
    db.refresh(task)
    return task


def get_pending_tasks(db: Session, user_id: int) -> list[Task]:
    return (
        db.query(Task)
        .filter(Task.user_id == user_id, Task.status == TaskStatus.pending)
        .order_by(Task.due_at)
        .all()
    )


def get_all_pending_tasks(db: Session) -> list[Task]:
    return db.query(Task).filter(Task.status == TaskStatus.pending).order_by(Task.due_at).all()


def get_todays_tasks(db: Session, user_id: int, user_tz: str) -> list[Task]:
    return get_tasks_for_day(db, user_id, user_tz, day_offset=0)


def get_tasks_for_day(db: Session, user_id: int, user_tz: str, day_offset: int = 0) -> list[Task]:
    """Tareas pendientes de un día según la zona del usuario. day_offset=1 -> mañana."""
    from datetime import timedelta
    from zoneinfo import ZoneInfo

    tz = ZoneInfo(user_tz)
    day_local = datetime.now(tz) + timedelta(days=day_offset)
    start = day_local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)
    end = day_local.replace(hour=23, minute=59, second=59, microsecond=0).astimezone(UTC)

    return (
        db.query(Task)
        .filter(
            Task.user_id == user_id,
            Task.status == TaskStatus.pending,
            Task.due_at >= start,
            Task.due_at <= end,
        )
        .order_by(Task.due_at)
        .all()
    )


def get_task_by_id(db: Session, task_id: int) -> Task | None:
    return db.query(Task).filter(Task.id == task_id).first()


def get_user_by_id(db: Session, user_id: int) -> User | None:
    return db.query(User).filter(User.id == user_id).first()


def update_task_status(db: Session, task: Task, status: TaskStatus) -> Task:
    task.status = status
    if status == TaskStatus.completed:
        task.completed_at = datetime.now(UTC)
    db.commit()
    db.refresh(task)
    return task


def record_reminder_sent(db: Session, task: Task, message_id: int | None) -> Task:
    """Registra un aviso enviado: hora, contador de insistencia y mensaje vigente."""
    task.last_notified_at = datetime.now(UTC)
    task.notify_count += 1
    task.last_reminder_message_id = message_id
    db.commit()
    return task


def clear_reminder_message(db: Session, task: Task) -> int | None:
    """Olvida el mensaje vigente y devuelve el id que tenía, para poder cerrarlo."""
    message_id = task.last_reminder_message_id
    if message_id is not None:
        task.last_reminder_message_id = None
        db.commit()
    return message_id


def postpone_task(db: Session, task: Task, due_at: datetime) -> Task:
    task.due_at = due_at
    task.last_notified_at = None  # permite reenviar el recordatorio
    task.notify_count = 0  # nueva ocurrencia: reinicia el ciclo de insistencia
    db.commit()
    db.refresh(task)
    return task

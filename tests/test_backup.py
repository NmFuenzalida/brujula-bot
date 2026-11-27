import json
from datetime import UTC, datetime

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models.expense import Expense
from app.models.task import Task, TaskStatus
from app.models.user import User
from app.services.backup_service import dump_database, load_backup


def _seed(engine):
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    user = User(
        telegram_user_id=1, telegram_chat_id=1, first_name="A", timezone="America/Santiago"
    )
    session.add(user)
    session.flush()
    session.add(
        Task(
            user_id=user.id,
            title="café",
            due_at=datetime(2026, 6, 10, 18, 0, tzinfo=UTC),
            status=TaskStatus.pending,
        )
    )
    session.add(Expense(user_id=user.id, amount=5000, description="sushi"))
    session.commit()
    session.close()


def test_backup_roundtrip():
    src = create_engine("sqlite:///:memory:")
    _seed(src)

    payload = json.loads(dump_database(src))

    dst = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(dst)
    counts = load_backup(dst, payload)

    assert counts == {"users": 1, "tasks": 1, "expenses": 1}

    session = sessionmaker(bind=dst)()
    assert session.query(Expense).one().amount == 5000
    # el datetime sobrevivió el round-trip a texto ISO y volvió a ser datetime
    # (no str). SQLite no persiste tzinfo al releer; en Postgres timestamptz sí.
    due_at = session.query(Task).one().due_at
    assert isinstance(due_at, datetime)
    assert due_at.replace(tzinfo=None) == datetime(2026, 6, 10, 18, 0)
    session.close()

import os
from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models.expense import Expense
from app.models.task import Task, TaskStatus
from app.models.user import User

DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "sqlite:///:memory:",
)


@pytest.fixture(scope="session")
def engine():
    test_engine = create_engine(DATABASE_URL)
    Base.metadata.create_all(test_engine)
    yield test_engine
    Base.metadata.drop_all(test_engine)


@pytest.fixture
def db(engine):
    session_factory = sessionmaker(bind=engine)
    session = session_factory()
    yield session
    session.rollback()
    session.close()


def test_create_user(db):
    user = User(
        telegram_user_id=123456789,
        telegram_chat_id=123456789,
        username="testuser",
        first_name="Test",
        timezone="America/Santiago",
    )
    db.add(user)
    db.flush()

    assert user.id is not None
    assert user.timezone == "America/Santiago"


def test_create_task(db):
    user = User(
        telegram_user_id=987654321,
        telegram_chat_id=987654321,
        first_name="Test2",
        timezone="America/Santiago",
    )
    db.add(user)
    db.flush()

    task = Task(
        user_id=user.id,
        title="Comprar café",
        due_at=datetime(2026, 6, 10, 18, 0, tzinfo=UTC),
        status=TaskStatus.pending,
    )
    db.add(task)
    db.flush()

    assert task.id is not None
    assert task.status == TaskStatus.pending
    assert task.last_notified_at is None


def test_create_expense(db):
    user = User(
        telegram_user_id=111222333,
        telegram_chat_id=111222333,
        first_name="Expense",
        timezone="America/Santiago",
    )
    db.add(user)
    db.flush()

    expense = Expense(user_id=user.id, amount=5000, description="cafe")
    db.add(expense)
    db.flush()

    assert expense.id is not None
    assert expense.amount == 5000
    assert expense.description == "cafe"


def test_task_status_values():
    assert TaskStatus.pending == "pending"
    assert TaskStatus.completed == "completed"
    assert TaskStatus.cancelled == "cancelled"

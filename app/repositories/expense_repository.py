from datetime import datetime

from sqlalchemy.orm import Session

from app.models.expense import Expense


def create_expense(
    db: Session, user_id: int, amount: int, description: str, category: str | None = None
) -> Expense:
    expense = Expense(
        user_id=user_id, amount=amount, description=description, category=category
    )
    db.add(expense)
    db.commit()
    db.refresh(expense)
    return expense


def get_expenses_between(
    db: Session, user_id: int, start_at: datetime, end_at: datetime
) -> list[Expense]:
    return (
        db.query(Expense)
        .filter(
            Expense.user_id == user_id,
            Expense.created_at >= start_at,
            Expense.created_at < end_at,
        )
        .order_by(Expense.created_at)
        .all()
    )

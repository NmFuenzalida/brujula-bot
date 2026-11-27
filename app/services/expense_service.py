"""Logica de negocio para registrar y resumir gastos."""

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.models.expense import Expense
from app.models.user import User
from app.repositories import expense_repository


@dataclass(frozen=True)
class ParsedExpense:
    amount: int
    description: str


def parse_expense_args(args: list[str]) -> ParsedExpense | str:
    if len(args) < 2:
        return "Uso: /gasto 5000 cafe"

    amount = _parse_amount(args[0])
    if amount is None or amount <= 0:
        return "El monto debe ser un numero positivo. Ejemplo: /gasto 5000 cafe"

    description = " ".join(args[1:]).strip()
    if not description:
        return "Agrega una descripcion. Ejemplo: /gasto 5000 cafe"

    return ParsedExpense(amount=amount, description=description)


def register_expense(db: Session, user: User, args: list[str]) -> tuple[Expense | None, str | None]:
    parsed = parse_expense_args(args)
    if isinstance(parsed, str):
        return None, parsed

    expense = expense_repository.create_expense(
        db=db,
        user_id=user.id,
        amount=parsed.amount,
        description=parsed.description,
    )
    return expense, None


def register_expenses_from_text(
    db: Session, user: User, text: str
) -> tuple[list[Expense] | None, str | None]:
    parsed = parse_expense_text(text)
    if parsed is None:
        return None, None
    if isinstance(parsed, str):
        return None, parsed

    expenses = [
        expense_repository.create_expense(
            db=db,
            user_id=user.id,
            amount=expense.amount,
            description=expense.description,
            # El camino regex no infiere categoría; "otros" mantiene los datos
            # consistentes con el camino LLM para futuros reportes.
            category="otros",
        )
        for expense in parsed
    ]
    return expenses, None


def parse_expense_text(text: str) -> list[ParsedExpense] | str | None:
    if not _looks_like_expense_text(text):
        return None

    matches = list(_EXPENSE_ITEM_RE.finditer(text))
    if not matches:
        return (
            "Entendi que quieres registrar un gasto, pero no pude leerlo. "
            "Ejemplo: gaste 5000 en cafe y 4000 en un helado"
        )

    expenses: list[ParsedExpense] = []
    for match in matches:
        amount = _parse_amount(match.group("amount"))
        description = _clean_description(match.group("description"))
        if amount is None or amount <= 0 or not description:
            continue
        expenses.append(ParsedExpense(amount=amount, description=description))

    if not expenses:
        return (
            "Entendi que quieres registrar un gasto, pero el monto o detalle no esta claro. "
            "Ejemplo: gaste 5000 en cafe"
        )

    return expenses


def get_current_week_expenses(db: Session, user: User) -> list[Expense]:
    start_at, end_at = current_week_bounds(user.timezone)
    return expense_repository.get_expenses_between(
        db=db,
        user_id=user.id,
        start_at=start_at,
        end_at=end_at,
    )


def current_week_bounds(user_tz: str) -> tuple[datetime, datetime]:
    tz = ZoneInfo(user_tz)
    now_local = datetime.now(tz)
    start_local = (now_local - timedelta(days=now_local.weekday())).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    end_local = start_local + timedelta(days=7)
    return start_local.astimezone(UTC), end_local.astimezone(UTC)


def format_expense_confirmation(expense: Expense) -> str:
    lines = [
        "💸 Gasto registrado",
        "",
        f"Monto: {_format_clp(expense.amount)}",
        f"Detalle: {expense.description}",
    ]
    if getattr(expense, "category", None):
        lines.append(f"Categoría: {expense.category}")
    return "\n".join(lines)


def format_expenses_confirmation(expenses: list[Expense]) -> str:
    if len(expenses) == 1:
        return format_expense_confirmation(expenses[0])

    total = sum(expense.amount for expense in expenses)
    lines = [
        "Gastos registrados",
        "",
        f"Total: {_format_clp(total)}",
        "",
    ]
    for expense in expenses:
        lines.append(f"- {_format_clp(expense.amount)} - {expense.description}")

    return "\n".join(lines)


def format_weekly_expenses(expenses: list[Expense]) -> str:
    if not expenses:
        return "No tienes gastos registrados esta semana."

    total = sum(expense.amount for expense in expenses)
    lines = [
        "Resumen de gastos de la semana",
        "",
        f"Total: {_format_clp(total)}",
        "",
    ]
    for expense in expenses:
        lines.append(f"- {_format_clp(expense.amount)} - {expense.description}")

    return "\n".join(lines)


def _parse_amount(value: str) -> int | None:
    cleaned = value.strip().replace("$", "").replace(".", "").replace(",", "")
    if not cleaned.isdigit():
        return None
    return int(cleaned)


def _format_clp(amount: int) -> str:
    return f"${amount:,}".replace(",", ".")


def _looks_like_expense_text(text: str) -> bool:
    normalized = _normalize(text)
    return bool(
        re.search(
            r"\b(gaste|gasto|pague|pago|compre|compra|registre|anote)\b",
            normalized,
        )
    )


def _clean_description(description: str) -> str:
    return description.strip(" .,;:")


def _normalize(text: str) -> str:
    translation = str.maketrans("áéíóúÁÉÍÓÚ", "aeiouAEIOU")
    return text.translate(translation).lower()


_EXPENSE_ITEM_RE = re.compile(
    r"(?P<amount>\$?\s*\d[\d.,]*)\s+(?:en|por)\s+(?P<description>.+?)"
    r"(?=(?:\s+y\s+\$?\s*\d[\d.,]*\s+(?:en|por)\s+)|"
    r"(?:[,;]\s*\$?\s*\d[\d.,]*\s+(?:en|por)\s+)|$)",
    re.IGNORECASE,
)

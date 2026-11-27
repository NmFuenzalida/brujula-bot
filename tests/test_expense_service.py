import os

os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test")

from app.services.expense_service import ParsedExpense, parse_expense_text


def test_parse_expense_text_multiple_items():
    result = parse_expense_text(
        "gasté 5000 en cafe y 4000 en un helado y 54000 en el supermercado"
    )

    assert result == [
        ParsedExpense(amount=5000, description="cafe"),
        ParsedExpense(amount=4000, description="un helado"),
        ParsedExpense(amount=54000, description="el supermercado"),
    ]


def test_parse_expense_text_with_symbols_and_dots():
    result = parse_expense_text("pagué $12.990 por supermercado y 1.500 en metro")

    assert result == [
        ParsedExpense(amount=12990, description="supermercado"),
        ParsedExpense(amount=1500, description="metro"),
    ]


def test_parse_expense_text_ignores_non_expense_messages():
    assert parse_expense_text("recuérdame comprar café mañana") is None

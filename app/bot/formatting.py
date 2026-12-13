"""Plain-text pieces of bot messages."""

from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from app.db.models import Expense

SYMBOLS = {"UAH": "₴", "EUR": "€", "USD": "$", "PLN": "zł", "CZK": "Kč", "GBP": "£"}


def money(amount: Decimal, currency: str) -> str:
    number = f"{amount:,.2f}".replace(",", " ").replace(".", ",")
    return f"{number} {SYMBOLS.get(currency, currency)}"


def local_time(moment: datetime, timezone: str) -> str:
    return moment.astimezone(ZoneInfo(timezone)).strftime("%d.%m.%Y %H:%M")


def summary(expense: Expense, timezone: str) -> str:
    """Shop, time, amount and category. The expense must have its category loaded."""
    head = " · ".join(filter(None, [expense.merchant, local_time(expense.spent_at, timezone)]))
    category = expense.category
    tail = money(expense.amount, expense.currency)
    if category:
        tail += " · " + " ".join(filter(None, [category.icon, category.name]))
    return f"🧾 {head}\n💸 {tail}"

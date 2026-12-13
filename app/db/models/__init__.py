"""Import every model here so that Alembic autogenerate sees it."""

from app.db.models.budget import Budget, BudgetPeriod
from app.db.models.category import Category
from app.db.models.expense import Expense, ExpenseSource
from app.db.models.receipt import (
    Receipt,
    ReceiptExtractorName,
    ReceiptItem,
    ReceiptSource,
    ReceiptStatus,
)
from app.db.models.user import User

__all__ = [
    "Budget",
    "BudgetPeriod",
    "Category",
    "Expense",
    "ExpenseSource",
    "Receipt",
    "ReceiptExtractorName",
    "ReceiptItem",
    "ReceiptSource",
    "ReceiptStatus",
    "User",
]

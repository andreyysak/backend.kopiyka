"""Import every model here so that Alembic autogenerate sees it."""

from app.db.models.bank import BankAccountCursor, BankTransaction
from app.db.models.budget import Budget, BudgetAlert, BudgetPeriod
from app.db.models.category import Category
from app.db.models.exchange_rate import ExchangeRate
from app.db.models.expense import Expense, ExpenseSource
from app.db.models.login_token import LoginToken
from app.db.models.merchant_rule import MerchantRule
from app.db.models.receipt import (
    Receipt,
    ReceiptExtractorName,
    ReceiptItem,
    ReceiptSource,
    ReceiptStatus,
)
from app.db.models.user import User

__all__ = [
    "BankAccountCursor",
    "BankTransaction",
    "Budget",
    "BudgetAlert",
    "BudgetPeriod",
    "Category",
    "ExchangeRate",
    "Expense",
    "ExpenseSource",
    "LoginToken",
    "MerchantRule",
    "Receipt",
    "ReceiptExtractorName",
    "ReceiptItem",
    "ReceiptSource",
    "ReceiptStatus",
    "User",
]

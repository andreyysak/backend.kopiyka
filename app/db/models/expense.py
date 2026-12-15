import enum
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    Enum,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, IdMixin, TimestampMixin
from app.db.models.category import Category
from app.db.models.receipt import Receipt


class ExpenseSource(enum.StrEnum):
    MANUAL_BOT = "manual_bot"
    MANUAL_WEB = "manual_web"
    RECEIPT = "receipt"
    BANK = "bank"


class Expense(IdMixin, TimestampMixin, Base):
    __tablename__ = "expenses"
    __table_args__ = (CheckConstraint("amount > 0", name="amount_positive"),)

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    category_id: Mapped[int | None] = mapped_column(
        ForeignKey("categories.id", ondelete="SET NULL")
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    currency: Mapped[str] = mapped_column(String(3))
    # `amount` in the user's base currency at the rate of the day it was spent. NULL while
    # there is no rate yet: such expenses are reported apart, never added to the totals
    amount_base: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    spent_at: Mapped[datetime] = mapped_column(server_default=func.now())
    merchant: Mapped[str | None] = mapped_column(String(255))
    note: Mapped[str | None] = mapped_column(Text)
    source: Mapped[ExpenseSource] = mapped_column(
        Enum(ExpenseSource, name="expense_source", values_callable=lambda e: [i.value for i in e])
    )
    # One expense per receipt
    receipt_id: Mapped[int | None] = mapped_column(
        ForeignKey("receipts.id", ondelete="SET NULL"), unique=True
    )
    deleted_at: Mapped[datetime | None]

    category: Mapped[Category | None] = relationship(lazy="raise")
    receipt: Mapped[Receipt | None] = relationship(lazy="raise")


Index("ix_expenses_user_id_spent_at", Expense.user_id, Expense.spent_at.desc())
Index(
    "ix_expenses_user_id_category_id_spent_at",
    Expense.user_id,
    Expense.category_id,
    Expense.spent_at,
)

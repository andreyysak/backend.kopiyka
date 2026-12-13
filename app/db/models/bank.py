from datetime import datetime
from decimal import Decimal

from sqlalchemy import ForeignKey, Numeric, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin


class BankTransaction(IdMixin, Base):
    """Every outgoing bank operation already seen, so that none is imported twice.

    The row outlives its expense: a deleted expense is not created again.
    """

    __tablename__ = "bank_transactions"
    __table_args__ = (UniqueConstraint("user_id", "external_id"),)

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    external_id: Mapped[str] = mapped_column(String(64))
    account_id: Mapped[str] = mapped_column(String(64))
    time: Mapped[datetime]
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))  # spent, in the account currency
    currency: Mapped[str] = mapped_column(String(3))
    operation_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))  # in the purchase currency
    mcc: Mapped[int]
    description: Mapped[str] = mapped_column(Text)
    # NULL: not an expense (own transfer, cash withdrawal) or the expense was hard-deleted
    expense_id: Mapped[int | None] = mapped_column(
        ForeignKey("expenses.id", ondelete="SET NULL"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class BankAccountCursor(IdMixin, Base):
    """Up to what moment an account has been read."""

    __tablename__ = "bank_account_cursors"
    __table_args__ = (UniqueConstraint("user_id", "account_id"),)

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    account_id: Mapped[str] = mapped_column(String(64))
    synced_to: Mapped[datetime]

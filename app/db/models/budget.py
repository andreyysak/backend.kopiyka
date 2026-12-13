import enum
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    Enum,
    ForeignKey,
    Numeric,
    String,
    UniqueConstraint,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin


class BudgetPeriod(enum.StrEnum):
    MONTHLY = "monthly"


class Budget(IdMixin, Base):
    __tablename__ = "budgets"
    __table_args__ = (
        # NULLS NOT DISTINCT: only one overall budget (category_id IS NULL) per period
        UniqueConstraint("user_id", "category_id", "period", postgresql_nulls_not_distinct=True),
        CheckConstraint("amount > 0", name="amount_positive"),
    )

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    # NULL = overall budget. CASCADE: SET NULL would silently turn it into an overall one
    category_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id", ondelete="CASCADE"))
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    currency: Mapped[str] = mapped_column(String(3))
    period: Mapped[BudgetPeriod] = mapped_column(
        Enum(BudgetPeriod, name="budget_period", values_callable=lambda e: [i.value for i in e]),
        server_default=BudgetPeriod.MONTHLY.value,
    )
    is_active: Mapped[bool] = mapped_column(server_default=true())

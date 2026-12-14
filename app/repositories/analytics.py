"""SQL aggregates over a user's expenses. Deleted ones never count."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Category, Expense


@dataclass(frozen=True, slots=True)
class Totals:
    total: Decimal = Decimal("0.00")
    count: int = 0
    receipts: int = 0  # expenses that came from a receipt


@dataclass(frozen=True, slots=True)
class CategoryTotal:
    category_id: int | None
    name: str | None
    icon: str | None
    color: str | None
    total: Decimal
    count: int


def _period(user_id: int, start: datetime, end: datetime) -> list[ColumnElement[bool]]:
    return [
        Expense.user_id == user_id,
        Expense.deleted_at.is_(None),
        Expense.spent_at >= start,
        Expense.spent_at < end,
    ]


class AnalyticsRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def totals(self, user_id: int, start: datetime, end: datetime) -> dict[str, Totals]:
        """Per currency in [start, end): amounts in different currencies are never added up."""
        query = (
            select(
                Expense.currency,
                func.sum(Expense.amount),
                func.count(),
                func.count(Expense.receipt_id),
            )
            .where(*_period(user_id, start, end))
            .group_by(Expense.currency)
        )
        rows = await self.session.execute(query)
        return {
            currency: Totals(total, count, receipts) for currency, total, count, receipts in rows
        }

    async def by_category(
        self, user_id: int, currency: str, start: datetime, end: datetime
    ) -> Sequence[CategoryTotal]:
        """The largest first; expenses without a category form one row."""
        total = func.sum(Expense.amount)
        query = (
            select(Category.id, Category.name, Category.icon, Category.color, total, func.count())
            .select_from(Expense)
            .outerjoin(Category, Category.id == Expense.category_id)
            .where(*_period(user_id, start, end), Expense.currency == currency)
            .group_by(Category.id)
            .order_by(total.desc(), Category.id)
        )
        return [CategoryTotal(*row) for row in await self.session.execute(query)]

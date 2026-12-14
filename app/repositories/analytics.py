"""SQL aggregates over a user's expenses. Deleted ones never count."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import ColumnElement, Date, DateTime, cast, func, literal, literal_column, select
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


@dataclass(frozen=True, slots=True)
class Bucket:
    start: date  # the day, the Monday or the 1st of the month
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

    async def timeseries(
        self,
        user_id: int,
        currency: str,
        start: datetime,
        end: datetime,
        *,
        unit: str,
        timezone: str,
        buckets: tuple[date, date],  # the first and the last one
        category_id: int | None = None,
    ) -> Sequence[Bucket]:
        """Sums per `unit` (day, week or month) of the local time; empty ones are zeros."""
        assert unit in ("day", "week", "month")  # goes into the SQL text
        conditions = [*_period(user_id, start, end), Expense.currency == currency]
        if category_id is not None:
            conditions.append(Expense.category_id == category_id)
        local = func.timezone(timezone, Expense.spent_at)
        rows = (
            select(
                cast(func.date_trunc(literal_column(f"'{unit}'"), local), Date).label("bucket"),
                Expense.amount,
            )
            .where(*conditions)
            .subquery()
        )
        sums = (
            select(
                rows.c.bucket,
                func.sum(rows.c.amount).label("total"),
                func.count().label("count"),
            )
            .group_by(rows.c.bucket)
            .subquery()
        )
        first, last = (
            literal(datetime.combine(day, time.min), DateTime(timezone=False)) for day in buckets
        )
        step: ColumnElement[timedelta] = literal_column(f"interval '1 {unit}'")
        series = select(
            cast(func.generate_series(first, last, step), Date).label("bucket")
        ).subquery()
        query = (
            select(
                series.c.bucket,
                func.coalesce(sums.c.total, literal_column("0.00")),
                func.coalesce(sums.c.count, 0),
            )
            .outerjoin(sums, sums.c.bucket == series.c.bucket)
            .order_by(series.c.bucket)
        )
        return [Bucket(*row) for row in await self.session.execute(query)]

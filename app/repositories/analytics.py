"""SQL aggregates over a user's expenses. Deleted ones never count.

Money is `amount_base`: in the user's base currency. An expense without it (no rate yet) is
left out of every sum and only shown by `unconverted`.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import ColumnElement, Date, DateTime, cast, func, literal, literal_column, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Category, Expense, Receipt, ReceiptItem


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


@dataclass(frozen=True, slots=True)
class MerchantTotal:
    merchant: str
    total: Decimal
    visits: int


@dataclass(frozen=True, slots=True)
class ItemTotal:
    name: str
    total: Decimal
    quantity: Decimal
    count: int  # in how many receipt lines it appeared


class ItemSort(StrEnum):
    TOTAL = "total"  # where the money goes
    COUNT = "count"  # what is bought most often


def _period(user_id: int, start: datetime, end: datetime) -> list[ColumnElement[bool]]:
    return [
        Expense.user_id == user_id,
        Expense.deleted_at.is_(None),
        Expense.spent_at >= start,
        Expense.spent_at < end,
    ]


def _converted(user_id: int, start: datetime, end: datetime) -> list[ColumnElement[bool]]:
    return [*_period(user_id, start, end), Expense.amount_base.is_not(None)]


class AnalyticsRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def totals(self, user_id: int, start: datetime, end: datetime) -> Totals:
        """Everything in [start, end) that has a sum in the base currency."""
        query = select(
            func.coalesce(func.sum(Expense.amount_base), 0),
            func.count(),
            func.count(Expense.receipt_id),
        ).where(*_converted(user_id, start, end))
        total, count, receipts = (await self.session.execute(query)).one()
        return Totals(Decimal(total).quantize(Decimal("0.01")), count, receipts)

    async def unconverted(self, user_id: int, start: datetime, end: datetime) -> dict[str, Decimal]:
        """What waits for a rate, per currency: shown apart, never added to the totals."""
        query = (
            select(Expense.currency, func.sum(Expense.amount))
            .where(*_period(user_id, start, end), Expense.amount_base.is_(None))
            .group_by(Expense.currency)
        )
        return {currency: total for currency, total in await self.session.execute(query)}

    async def by_category(
        self, user_id: int, start: datetime, end: datetime
    ) -> Sequence[CategoryTotal]:
        """The largest first; expenses without a category form one row."""
        total = func.coalesce(func.sum(Expense.amount_base), 0)
        query = (
            select(Category.id, Category.name, Category.icon, Category.color, total, func.count())
            .select_from(Expense)
            .outerjoin(Category, Category.id == Expense.category_id)
            .where(*_converted(user_id, start, end))
            .group_by(Category.id)
            .order_by(total.desc(), Category.id)
        )
        return [CategoryTotal(*row) for row in await self.session.execute(query)]

    async def timeseries(
        self,
        user_id: int,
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
        conditions = _converted(user_id, start, end)
        if category_id is not None:
            conditions.append(Expense.category_id == category_id)
        local = func.timezone(timezone, Expense.spent_at)
        rows = (
            select(
                cast(func.date_trunc(literal_column(f"'{unit}'"), local), Date).label("bucket"),
                Expense.amount_base.label("amount"),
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

    async def merchants(
        self, user_id: int, start: datetime, end: datetime
    ) -> Sequence[MerchantTotal]:
        """As written on the expenses: different spellings are still apart."""
        query = (
            select(Expense.merchant, func.coalesce(func.sum(Expense.amount_base), 0), func.count())
            .where(*_converted(user_id, start, end))
            .where(func.trim(Expense.merchant) != "")
            .group_by(Expense.merchant)
        )
        # NULL names never get here: the condition above is not true for them
        rows = await self.session.execute(query)
        return [MerchantTotal(str(merchant), total, visits) for merchant, total, visits in rows]

    async def items(
        self,
        user_id: int,
        start: datetime,
        end: datetime,
        *,
        sort: ItemSort,
        limit: int,
    ) -> Sequence[ItemTotal]:
        """Goods from the receipts of the period, grouped regardless of case and spacing."""
        key = func.lower(func.trim(func.regexp_replace(ReceiptItem.name, r"\s+", " ", "g"))).label(
            "key"
        )
        lines = (
            select(
                key,
                ReceiptItem.name,
                # A line in the receipt's currency, at the rate its expense was converted by
                func.round(ReceiptItem.total * Expense.amount_base / Expense.amount, 2).label(
                    "total"
                ),
                ReceiptItem.quantity,
            )
            .join(Receipt, Receipt.id == ReceiptItem.receipt_id)
            .join(Expense, Expense.receipt_id == Receipt.id)
            .where(*_converted(user_id, start, end))
            .where(ReceiptItem.total > 0)  # discounts are not goods
            .subquery()
        )
        total, count = func.sum(lines.c.total), func.count()
        order = (total, count) if sort is ItemSort.TOTAL else (count, total)
        query = (
            select(
                func.mode().within_group(lines.c.name),  # the most usual spelling
                total,
                func.sum(lines.c.quantity),
                count,
            )
            .group_by(lines.c.key)
            .order_by(*(column.desc() for column in order), lines.c.key)
            .limit(limit)
        )
        return [ItemTotal(*row) for row in await self.session.execute(query)]

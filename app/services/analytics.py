"""Spending reports, shared by the bot and the API. Periods follow the user's calendar."""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ValidationError
from app.db.models import User
from app.repositories.analytics import (
    AnalyticsRepository,
    Bucket,
    CategoryTotal,
    ItemSort,
    ItemTotal,
    MerchantTotal,
    Totals,
)
from app.services.categories import CategoryService
from app.services.merchants import normalize_merchant


class Period(StrEnum):
    DAY = "day"
    WEEK = "week"  # from Monday
    MONTH = "month"


MAX_BUCKETS = 1100  # three years by days: more is not a chart


class Granularity(StrEnum):
    DAY = "day"
    WEEK = "week"
    MONTH = "month"


def bucket_start(unit: Granularity, day: date) -> date:
    return period_dates(Period(unit.value), day)[0]


def bucket_count(unit: Granularity, first: date, last: date) -> int:
    start, end = bucket_start(unit, first), bucket_start(unit, last)
    if unit is Granularity.MONTH:
        return (end.year - start.year) * 12 + end.month - start.month + 1
    return (end - start).days // (7 if unit is Granularity.WEEK else 1) + 1


def period_dates(period: Period, day: date) -> tuple[date, date]:
    """[first day, the day after the last one] of the period that contains `day`."""
    if period is Period.DAY:
        return day, day + timedelta(days=1)
    if period is Period.WEEK:
        monday = day - timedelta(days=day.weekday())
        return monday, monday + timedelta(days=7)
    first = day.replace(day=1)
    return first, (first + timedelta(days=32)).replace(day=1)


def previous_dates(period: Period, today: date) -> tuple[date, date]:
    """The same stretch of the period before: an unfinished month is not compared with a
    whole one."""
    first, _ = period_dates(period, today)
    before, _ = period_dates(period, first - timedelta(days=1))
    # A shorter previous month ends before the 31st
    return before, min(before + (today - first) + timedelta(days=1), first)


@dataclass(frozen=True, slots=True)
class Summary:
    date_from: date
    date_to: date  # the last day, included
    currency: str
    total: Decimal
    count: int
    receipts_count: int
    previous_from: date
    previous_to: date
    previous_total: Decimal
    change_pct: Decimal | None  # None: there was nothing to compare with
    categories: Sequence[CategoryTotal]
    other_currencies: dict[str, Decimal]
    days_elapsed: int = 0  # how many days of the period have begun, today included
    month_days: int | None = None  # set for the running month only: there is a forecast

    @property
    def avg_expense(self) -> Decimal:
        return _cents(self.total / self.count) if self.count else Decimal("0.00")

    @property
    def daily_avg(self) -> Decimal:
        return _cents(self.total / self.days_elapsed) if self.days_elapsed else Decimal("0.00")

    @property
    def forecast_month_total(self) -> Decimal | None:
        """Straight line: the month goes on as it has so far."""
        if self.month_days is None or not self.days_elapsed:
            return None
        return _cents(self.total / self.days_elapsed * self.month_days)


def _cents(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), ROUND_HALF_UP)


class AnalyticsService:
    def __init__(self, session: AsyncSession) -> None:
        self.analytics = AnalyticsRepository(session)
        self.categories = CategoryService(session)

    async def by_category(self, user: User, first: date, last: date) -> Sequence[CategoryTotal]:
        """Both dates included, the largest category first."""
        start, end = _moments(user, (first, last + timedelta(days=1)))
        return await self.analytics.by_category(user.id, user.default_currency, start, end)

    async def top_merchants(
        self, user: User, first: date, last: date, limit: int
    ) -> Sequence[MerchantTotal]:
        """Both dates included; spellings of one shop are added up, the dearest first."""
        start, end = _moments(user, (first, last + timedelta(days=1)))
        rows = await self.analytics.merchants(user.id, user.default_currency, start, end)
        shops: dict[str, list[MerchantTotal]] = {}
        for row in rows:
            shops.setdefault(normalize_merchant(row.merchant).casefold(), []).append(row)
        merged = [
            MerchantTotal(
                # The most visited spelling names an unknown shop
                merchant=normalize_merchant(
                    min(same, key=lambda row: (-row.visits, row.merchant)).merchant
                ),
                total=sum((row.total for row in same), Decimal(0)),
                visits=sum(row.visits for row in same),
            )
            for same in shops.values()
        ]
        merged.sort(key=lambda shop: (-shop.total, shop.merchant))
        return merged[:limit]

    async def top_items(
        self, user: User, first: date, last: date, *, sort: ItemSort, limit: int
    ) -> Sequence[ItemTotal]:
        start, end = _moments(user, (first, last + timedelta(days=1)))
        return await self.analytics.items(
            user.id, user.default_currency, start, end, sort=sort, limit=limit
        )

    async def timeseries(
        self,
        user: User,
        first: date,
        last: date,
        unit: Granularity,
        category_id: int | None = None,
    ) -> Sequence[Bucket]:
        """Every day, week or month touching the dates; only the dates themselves are summed."""
        if bucket_count(unit, first, last) > MAX_BUCKETS:
            raise ValidationError(
                "Завеликий період: обери більший крок", code="date_range_too_long"
            )
        if category_id is not None:
            await self.categories.get(user.id, category_id)  # someone else's: not found
        start, end = _moments(user, (first, last + timedelta(days=1)))
        return await self.analytics.timeseries(
            user.id,
            user.default_currency,
            start,
            end,
            unit=unit.value,
            timezone=user.timezone,
            buckets=(bucket_start(unit, first), bucket_start(unit, last)),
            category_id=category_id,
        )

    async def summary(
        self,
        user: User,
        period: Period,
        today: date | None = None,
        *,
        day: date | None = None,
    ) -> Summary:
        """The calendar period that contains `day` (by default the current one)."""
        today = today or _today(user)
        day = day or today
        current = period_dates(period, day)
        if current[0] <= today < current[1]:  # running: compare what has passed of both
            previous = previous_dates(period, today)
        else:
            previous = period_dates(period, current[0] - timedelta(days=1))
        summary = await self._summary(user, current, previous, today)
        if period is Period.MONTH and current[0] <= today < current[1]:
            summary = replace(summary, month_days=(current[1] - current[0]).days)
        return summary

    async def range_summary(
        self, user: User, first: date, last: date, today: date | None = None
    ) -> Summary:
        """Any dates, both included, against the same number of days right before them."""
        today = today or _today(user)
        end = last + timedelta(days=1)
        before = first - (end - first)
        passed = min(today + timedelta(days=1), end) - first if first <= today else end - first
        return await self._summary(user, (first, end), (before, before + passed), today)

    async def _summary(
        self,
        user: User,
        current: tuple[date, date],
        previous: tuple[date, date],
        today: date,
    ) -> Summary:
        """In the user's currency; other currencies are listed apart."""
        totals = await self.analytics.totals(user.id, *_moments(user, current))
        before = await self.analytics.totals(user.id, *_moments(user, previous))
        currency = user.default_currency
        mine = totals.get(currency, Totals())
        previous_total = before.get(currency, Totals()).total
        days_elapsed = max(0, (min(today + timedelta(days=1), current[1]) - current[0]).days)
        change = None
        if previous_total and days_elapsed:  # a period still ahead has nothing to compare
            change = ((mine.total - previous_total) / previous_total * 100).quantize(
                Decimal("0.1"), ROUND_HALF_UP
            )
        return Summary(
            date_from=current[0],
            date_to=current[1] - timedelta(days=1),
            currency=currency,
            total=mine.total,
            count=mine.count,
            receipts_count=mine.receipts,
            previous_from=previous[0],
            previous_to=previous[1] - timedelta(days=1),
            previous_total=previous_total,
            change_pct=change,
            categories=await self.analytics.by_category(
                user.id, currency, *_moments(user, current)
            ),
            other_currencies={
                code: value.total for code, value in sorted(totals.items()) if code != currency
            },
            days_elapsed=days_elapsed,
        )


def _moments(user: User, dates: tuple[date, date]) -> tuple[datetime, datetime]:
    """Midnights of the user's calendar."""
    zone = ZoneInfo(user.timezone)
    start, end = (datetime.combine(day, time.min, zone) for day in dates)
    return start, end


def _today(user: User) -> date:
    return datetime.now(ZoneInfo(user.timezone)).date()

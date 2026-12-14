"""Spending reports, shared by the bot and the API. Periods follow the user's calendar."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User
from app.repositories.analytics import AnalyticsRepository, CategoryTotal, Totals


class Period(StrEnum):
    DAY = "day"
    WEEK = "week"  # from Monday
    MONTH = "month"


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


class AnalyticsService:
    def __init__(self, session: AsyncSession) -> None:
        self.analytics = AnalyticsRepository(session)

    async def summary(self, user: User, period: Period, today: date | None = None) -> Summary:
        """The current period in the user's currency; other currencies are listed apart."""
        zone = ZoneInfo(user.timezone)
        today = today or datetime.now(zone).date()

        def moments(dates: tuple[date, date]) -> tuple[datetime, datetime]:
            start, end = (datetime.combine(day, time.min, zone) for day in dates)
            return start, end

        current, previous = period_dates(period, today), previous_dates(period, today)
        totals = await self.analytics.totals(user.id, *moments(current))
        before = await self.analytics.totals(user.id, *moments(previous))
        currency = user.default_currency
        mine = totals.get(currency, Totals())
        previous_total = before.get(currency, Totals()).total
        change = None
        if previous_total:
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
            categories=await self.analytics.by_category(user.id, currency, *moments(current)),
            other_currencies={
                code: value.total for code, value in sorted(totals.items()) if code != currency
            },
        )

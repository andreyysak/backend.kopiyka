from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import CurrentUser, SessionDep
from app.api.v1.schemas.analytics import BucketRead, CategoryShare, SummaryRead
from app.core.exceptions import ValidationError
from app.services.analytics import AnalyticsService, Granularity, Period

router = APIRouter(prefix="/analytics", tags=["analytics"])

# Wide enough for any expense, narrow enough for date arithmetic never to overflow
FIRST_DAY, LAST_DAY = date(2000, 1, 1), date(2100, 12, 31)
Day = Annotated[date | None, Query(ge=FIRST_DAY, le=LAST_DAY)]
RequiredDay = Annotated[date, Query(ge=FIRST_DAY, le=LAST_DAY)]


def _bad_range() -> ValidationError:
    return ValidationError(
        "Вкажіть обидві дати, date_from не пізніше date_to", code="invalid_date_range"
    )


@router.get("/summary", name="summary")
async def summary(
    user: CurrentUser,
    session: SessionDep,
    period: Period | None = None,
    day: Annotated[Day, Query(alias="date")] = None,
    date_from: Day = None,
    date_to: Day = None,
) -> SummaryRead:
    """Either `period` with any `date` inside it (by default the current month),
    or `date_from` with `date_to`, both included."""
    service = AnalyticsService(session)
    if date_from is None and date_to is None:
        found = await service.summary(user, period or Period.MONTH, day=day)
        return SummaryRead.of(found)
    if date_from is None or date_to is None or date_from > date_to:
        raise _bad_range()
    if period is not None or day is not None:
        raise ValidationError(
            "Вкажіть або period, або date_from і date_to", code="conflicting_period"
        )
    return SummaryRead.of(await service.range_summary(user, date_from, date_to))


@router.get("/by-category", name="by_category")
async def by_category(
    user: CurrentUser, session: SessionDep, date_from: RequiredDay, date_to: RequiredDay
) -> list[CategoryShare]:
    """Spending per category for the dates, both included; the largest first."""
    if date_from > date_to:
        raise _bad_range()
    rows = await AnalyticsService(session).by_category(user, date_from, date_to)
    return CategoryShare.list_of(rows)


@router.get("/timeseries", name="timeseries")
async def timeseries(
    user: CurrentUser,
    session: SessionDep,
    date_from: RequiredDay,
    date_to: RequiredDay,
    granularity: Granularity = Granularity.DAY,
    category_id: int | None = None,
) -> list[BucketRead]:
    """Spending over time without gaps: empty intervals are zeros."""
    if date_from > date_to:
        raise _bad_range()
    rows = await AnalyticsService(session).timeseries(
        user, date_from, date_to, granularity, category_id
    )
    return BucketRead.list_of(rows)


@router.get("/heatmap", name="heatmap")
async def heatmap(
    user: CurrentUser,
    session: SessionDep,
    year: Annotated[int, Query(ge=FIRST_DAY.year, le=LAST_DAY.year)],
) -> list[BucketRead]:
    """Every day of the year, for a calendar heatmap."""
    rows = await AnalyticsService(session).timeseries(
        user, date(year, 1, 1), date(year, 12, 31), Granularity.DAY
    )
    return BucketRead.list_of(rows)

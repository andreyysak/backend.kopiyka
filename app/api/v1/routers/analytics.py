from datetime import date, datetime
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Query

from app.api.deps import CurrentUser, SessionDep
from app.api.v1.schemas.analytics import (
    BucketRead,
    CategoryShare,
    ItemRead,
    MerchantRead,
    SummaryRead,
)
from app.api.v1.schemas.budgets import BudgetProgressRead
from app.core.exceptions import ValidationError
from app.repositories.analytics import ItemSort
from app.services.analytics import AnalyticsService, Granularity, Period
from app.services.budgets import BudgetService
from app.services.categories import CategoryService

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


Limit = Annotated[int, Query(ge=1, le=100)]


@router.get("/top-merchants", name="top_merchants")
async def top_merchants(
    user: CurrentUser,
    session: SessionDep,
    date_from: RequiredDay,
    date_to: RequiredDay,
    limit: Limit = 10,
) -> list[MerchantRead]:
    """Shops by money spent; expenses without a shop are not counted."""
    if date_from > date_to:
        raise _bad_range()
    rows = await AnalyticsService(session).top_merchants(user, date_from, date_to, limit)
    return MerchantRead.list_of(rows)


@router.get("/top-items", name="top_items")
async def top_items(
    user: CurrentUser,
    session: SessionDep,
    date_from: RequiredDay,
    date_to: RequiredDay,
    sort: ItemSort = ItemSort.TOTAL,
    limit: Limit = 20,
) -> list[ItemRead]:
    """Goods from receipts, the dearest or the most frequent first."""
    if date_from > date_to:
        raise _bad_range()
    rows = await AnalyticsService(session).top_items(
        user, date_from, date_to, sort=sort, limit=limit
    )
    return ItemRead.list_of(rows)


@router.get("/budgets", name="budgets")
async def budgets(
    user: CurrentUser,
    session: SessionDep,
    month: Annotated[str | None, Query(pattern=r"^20\d\d-(0[1-9]|1[0-2])$")] = None,
) -> list[BudgetProgressRead]:
    """How much of every active budget is spent in the month (by default the current one)."""
    if month is None:
        day = datetime.now(ZoneInfo(user.timezone)).date()
    else:
        day = date.fromisoformat(f"{month}-01")
    progress = await BudgetService(session).get_budget_progress(user, day)
    visible = await CategoryService(session).list(user.id, include_archived=True)
    by_id = {category.id: category for category in visible}
    return [
        BudgetProgressRead.of(item, by_id.get(item.budget.category_id or 0)) for item in progress
    ]

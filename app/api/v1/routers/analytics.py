from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import CurrentUser, SessionDep
from app.api.v1.schemas.analytics import SummaryRead
from app.core.exceptions import ValidationError
from app.services.analytics import AnalyticsService, Period

router = APIRouter(prefix="/analytics", tags=["analytics"])

# Wide enough for any expense, narrow enough for date arithmetic never to overflow
Day = Annotated[date | None, Query(ge=date(2000, 1, 1), le=date(2100, 12, 31))]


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
        raise ValidationError(
            "Вкажіть обидві дати, date_from не пізніше date_to", code="invalid_date_range"
        )
    if period is not None or day is not None:
        raise ValidationError(
            "Вкажіть або period, або date_from і date_to", code="conflicting_period"
        )
    return SummaryRead.of(await service.range_summary(user, date_from, date_to))

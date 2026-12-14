from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User
from app.services.analytics import AnalyticsService, Period
from tests.integration.test_analytics import spend

URL = "/api/v1/analytics/summary"
KYIV = ZoneInfo("Europe/Kyiv")


async def test_past_month(
    client: AsyncClient,
    session: AsyncSession,
    auth_headers: dict[str, str],
    user: User,
    other_user: User,
) -> None:
    await spend(session, user, "100", "2025-02-01 00:00")
    await spend(session, user, "200.50", "2025-02-28 23:59")  # the last day of the month
    await spend(session, user, "5", "2025-03-01 00:00")
    await spend(session, user, "200", "2025-01-31 23:59")  # the previous month, its last day
    await spend(session, user, "9", "2025-02-10 12:00", currency="EUR")
    await spend(session, other_user, "999", "2025-02-10 12:00")

    response = await client.get(f"{URL}?period=month&date=2025-02-15", headers=auth_headers)

    assert response.status_code == 200
    assert response.json() == {
        "period": {"from": "2025-02-01", "to": "2025-02-28"},
        "total": "300.50",
        "currency": "UAH",
        "count": 2,
        "avg_expense": "150.25",
        "receipts_count": 0,
        "previous_total": "200.00",
        "change_pct": 50.3,  # 50.25 rounded half up
        "daily_avg": "10.73",
        "forecast_month_total": None,
    }


async def test_current_month_by_default(client: AsyncClient, auth_headers: dict[str, str]) -> None:
    today = datetime.now(KYIV).date()

    body = (await client.get(URL, headers=auth_headers)).json()

    assert body["period"]["from"] == today.replace(day=1).isoformat()
    assert (body["total"], body["avg_expense"], body["daily_avg"]) == ("0.00", "0.00", "0.00")
    assert body["change_pct"] is None and body["forecast_month_total"] == "0.00"


async def test_running_month_averages_and_forecast(session: AsyncSession, user: User) -> None:
    await spend(session, user, "100", "2026-12-01 10:00")
    await spend(session, user, "40", "2026-12-10 10:00")
    await spend(session, user, "70", "2026-11-10 10:00")
    await spend(session, user, "999", "2026-11-11 10:00")  # past the compared stretch

    found = await AnalyticsService(session).summary(user, Period.MONTH, date(2026, 12, 10))

    assert (found.days_elapsed, found.daily_avg) == (10, Decimal("14.00"))
    assert found.forecast_month_total == Decimal("434.00")  # 14 a day for 31 days
    assert (found.previous_total, found.change_pct) == (Decimal(70), Decimal("100.0"))


@pytest.mark.parametrize("period", [Period.DAY, Period.WEEK])
async def test_only_the_month_has_a_forecast(
    session: AsyncSession, user: User, period: Period
) -> None:
    await spend(session, user, "10", "2026-12-10 10:00")

    found = await AnalyticsService(session).summary(user, period, date(2026, 12, 10))

    assert found.forecast_month_total is None and found.total == Decimal(10)


async def test_period_still_ahead(session: AsyncSession, user: User) -> None:
    await spend(session, user, "10", "2026-12-10 10:00")

    found = await AnalyticsService(session).summary(
        user, Period.MONTH, date(2026, 12, 14), day=date(2027, 2, 1)
    )

    assert (found.days_elapsed, found.change_pct, found.forecast_month_total) == (0, None, None)
    assert found.daily_avg == Decimal(0)


async def test_custom_range_over_the_clock_change(
    client: AsyncClient, session: AsyncSession, auth_headers: dict[str, str], user: User
) -> None:
    # Clocks in Kyiv went back on 26.10.2025
    await spend(session, user, "1", "2025-10-25 00:00")
    await spend(session, user, "2", "2025-10-27 23:59")
    await spend(session, user, "400", "2025-10-28 00:00")
    await spend(session, user, "4", "2025-10-22 00:00")  # the three days before
    await spend(session, user, "800", "2025-10-21 23:59")

    response = await client.get(
        f"{URL}?date_from=2025-10-25&date_to=2025-10-27", headers=auth_headers
    )

    body = response.json()
    assert (body["total"], body["previous_total"], body["daily_avg"]) == ("3.00", "4.00", "1.00")
    assert body["change_pct"] == -25.0 and body["forecast_month_total"] is None


async def test_running_range_compares_the_same_number_of_days(
    session: AsyncSession, user: User
) -> None:
    await spend(session, user, "10", "2026-12-01 10:00")
    await spend(session, user, "5", "2026-11-21 10:00")
    await spend(session, user, "999", "2026-11-23 10:00")  # the third day of the range before

    found = await AnalyticsService(session).range_summary(
        user, date(2026, 12, 1), date(2026, 12, 10), today=date(2026, 12, 2)
    )

    assert (found.previous_total, found.days_elapsed) == (Decimal(5), 2)
    assert found.previous_to == date(2026, 11, 22)


async def test_one_day_range_is_today(session: AsyncSession, user: User) -> None:
    day = date.today() - timedelta(days=400)

    found = await AnalyticsService(session).range_summary(user, day, day)

    assert (found.date_from, found.date_to, found.days_elapsed) == (day, day, 1)


@pytest.mark.parametrize(
    ("query", "code"),
    [
        ("date_from=2025-01-02", "invalid_date_range"),
        ("date_to=2025-01-02", "invalid_date_range"),
        ("date_from=2025-01-02&date_to=2025-01-01", "invalid_date_range"),
        ("date_from=2025-01-01&date_to=2025-01-02&period=week", "conflicting_period"),
        ("date_from=2025-01-01&date_to=2025-01-02&date=2025-01-01", "conflicting_period"),
        ("period=year", "validation_error"),
        ("date=0001-01-01", "validation_error"),
        ("date_from=2025-01-01&date_to=9999-12-31", "validation_error"),
    ],
)
async def test_bad_parameters(
    client: AsyncClient, auth_headers: dict[str, str], query: str, code: str
) -> None:
    response = await client.get(f"{URL}?{query}", headers=auth_headers)

    assert (response.status_code, response.json()["error"]["code"]) == (422, code)


async def test_requires_a_token(client: AsyncClient) -> None:
    assert (await client.get(URL)).status_code == 401

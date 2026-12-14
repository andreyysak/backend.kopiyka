from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Category, User
from tests.integration.test_analytics import spend

URL = "/api/v1/analytics"


@pytest.fixture
async def food(session: AsyncSession) -> Category:
    category = Category(name="Їжа", icon="🍞", color="#000000")
    session.add(category)
    await session.flush()
    return category


def points(body: list[dict[str, Any]]) -> list[tuple[str, str, int]]:
    return [(row["bucket"], row["total"], row["count"]) for row in body]


async def test_by_category(
    client: AsyncClient,
    session: AsyncSession,
    auth_headers: dict[str, str],
    user: User,
    other_user: User,
    food: Category,
) -> None:
    await spend(session, user, "20", "2025-03-01 00:00", category_id=food.id)
    await spend(session, user, "40", "2025-03-31 23:59", category_id=food.id)
    await spend(session, user, "30", "2025-03-15 12:00")
    await spend(session, user, "999", "2025-04-01 00:00")
    await spend(session, user, "999", "2025-03-10 12:00", currency="EUR")
    await spend(session, user, "999", "2025-03-10 12:00", deleted_at=func.now())
    await spend(session, other_user, "999", "2025-03-10 12:00")

    response = await client.get(
        f"{URL}/by-category?date_from=2025-03-01&date_to=2025-03-31", headers=auth_headers
    )

    assert response.json() == [
        {
            "category_id": food.id,
            "name": "Їжа",
            "icon": "🍞",
            "color": "#000000",
            "total": "60.00",
            "share": 0.6667,
            "count": 2,
        },
        {
            "category_id": None,
            "name": "Без категорії",
            "icon": None,
            "color": None,
            "total": "30.00",
            "share": 0.3333,
            "count": 1,
        },
    ]


async def test_days_without_gaps_in_local_time(
    client: AsyncClient, session: AsyncSession, auth_headers: dict[str, str], user: User
) -> None:
    # 00:30 in Kyiv is still the previous day in UTC; the clocks move on 30.03.2025
    await spend(session, user, "1", "2025-03-29 00:30")
    await spend(session, user, "2", "2025-03-31 00:30")
    await spend(session, user, "4", "2025-03-31 23:59")

    response = await client.get(
        f"{URL}/timeseries?date_from=2025-03-29&date_to=2025-03-31", headers=auth_headers
    )

    assert points(response.json()) == [
        ("2025-03-29", "1.00", 1),
        ("2025-03-30", "0.00", 0),
        ("2025-03-31", "6.00", 2),
    ]


@pytest.mark.parametrize(
    ("granularity", "expected"),
    [
        # 01.01.2025 is a Wednesday: its week began in the previous year
        (
            "week",
            [("2024-12-30", "1.00", 1), ("2025-01-06", "0.00", 0), ("2025-01-13", "2.00", 1)],
        ),
        ("month", [("2025-01-01", "3.00", 2)]),
    ],
)
async def test_weeks_and_months(
    client: AsyncClient,
    session: AsyncSession,
    auth_headers: dict[str, str],
    user: User,
    granularity: str,
    expected: list[tuple[str, str, int]],
) -> None:
    await spend(session, user, "99", "2024-12-31 12:00")  # same week, before date_from
    await spend(session, user, "1", "2025-01-02 12:00")
    await spend(session, user, "2", "2025-01-15 12:00")

    response = await client.get(
        f"{URL}/timeseries?date_from=2025-01-01&date_to=2025-01-15&granularity={granularity}",
        headers=auth_headers,
    )

    assert points(response.json()) == expected


async def test_one_category_over_months(
    client: AsyncClient,
    session: AsyncSession,
    auth_headers: dict[str, str],
    user: User,
    food: Category,
) -> None:
    await spend(session, user, "5", "2025-01-31 12:00", category_id=food.id)
    await spend(session, user, "7", "2025-03-01 12:00", category_id=food.id)
    await spend(session, user, "99", "2025-02-01 12:00")

    response = await client.get(
        f"{URL}/timeseries?date_from=2025-01-15&date_to=2025-03-15"
        f"&granularity=month&category_id={food.id}",
        headers=auth_headers,
    )

    assert points(response.json()) == [
        ("2025-01-01", "5.00", 1),
        ("2025-02-01", "0.00", 0),
        ("2025-03-01", "7.00", 1),
    ]


async def test_someone_elses_category(
    client: AsyncClient,
    session: AsyncSession,
    auth_headers: dict[str, str],
    other_user: User,
) -> None:
    theirs = Category(name="Чуже", user_id=other_user.id)
    session.add(theirs)
    await session.flush()

    response = await client.get(
        f"{URL}/timeseries?date_from=2025-01-01&date_to=2025-01-02&category_id={theirs.id}",
        headers=auth_headers,
    )

    assert (response.status_code, response.json()["error"]["code"]) == (404, "category_not_found")


async def test_heatmap_covers_a_leap_year(
    client: AsyncClient, session: AsyncSession, auth_headers: dict[str, str], user: User
) -> None:
    await spend(session, user, "3", "2024-02-29 12:00")

    body = (await client.get(f"{URL}/heatmap?year=2024", headers=auth_headers)).json()

    assert len(body) == 366 and sum(row["count"] for row in body) == 1
    assert {"bucket": "2024-02-29", "total": "3.00", "count": 1} in body


async def test_nothing_spent(client: AsyncClient, auth_headers: dict[str, str]) -> None:
    response = await client.get(
        f"{URL}/by-category?date_from=2025-01-01&date_to=2025-01-31", headers=auth_headers
    )

    assert response.json() == []


@pytest.mark.parametrize(
    ("path", "code"),
    [
        ("by-category?date_from=2025-01-02&date_to=2025-01-01", "invalid_date_range"),
        ("timeseries?date_from=2025-01-02&date_to=2025-01-01", "invalid_date_range"),
        ("timeseries?date_from=2020-01-01&date_to=2025-01-01", "date_range_too_long"),
        ("by-category?date_from=2025-01-01", "validation_error"),
        ("timeseries?date_from=2025-01-01&date_to=2025-01-02&granularity=year", "validation_error"),
        ("heatmap?year=1999", "validation_error"),
    ],
)
async def test_bad_parameters(
    client: AsyncClient, auth_headers: dict[str, str], path: str, code: str
) -> None:
    response = await client.get(f"{URL}/{path}", headers=auth_headers)

    assert (response.status_code, response.json()["error"]["code"]) == (422, code)


@pytest.mark.parametrize("granularity", ["week", "month"])
async def test_long_range_fits_with_a_bigger_step(
    client: AsyncClient, auth_headers: dict[str, str], granularity: str
) -> None:
    response = await client.get(
        f"{URL}/timeseries?date_from=2020-01-01&date_to=2025-01-01&granularity={granularity}",
        headers=auth_headers,
    )

    assert response.status_code == 200


@pytest.mark.parametrize("path", ["by-category", "timeseries", "heatmap"])
async def test_charts_require_a_token(client: AsyncClient, path: str) -> None:
    assert (await client.get(f"{URL}/{path}")).status_code == 401

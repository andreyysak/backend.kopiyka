from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Category, User
from tests.integration.test_analytics import spend

URL = "/api/v1/budgets"


@pytest.fixture
async def food(session: AsyncSession) -> Category:
    category = Category(name="Їжа", icon="🍞")
    session.add(category)
    await session.flush()
    return category


async def test_crud(client: AsyncClient, auth_headers: dict[str, str], food: Category) -> None:
    created = await client.post(
        URL, json={"amount": "500", "category_id": food.id}, headers=auth_headers
    )
    overall = await client.post(
        URL, json={"amount": "9000.50", "currency": "EUR"}, headers=auth_headers
    )

    assert created.status_code == 201
    budget = created.json()
    assert budget == {
        "id": budget["id"],
        "category_id": food.id,
        "amount": "500.00",
        "currency": "UAH",
        "period": "monthly",
        "is_active": True,
    }
    listed = (await client.get(URL, headers=auth_headers)).json()
    assert [item["id"] for item in listed] == [overall.json()["id"], budget["id"]]

    url = f"{URL}/{budget['id']}"
    changed = await client.patch(
        url, json={"amount": "700", "is_active": False}, headers=auth_headers
    )
    assert (changed.json()["amount"], changed.json()["is_active"]) == ("700.00", False)
    assert (await client.get(url, headers=auth_headers)).json() == changed.json()
    assert (await client.delete(url, headers=auth_headers)).status_code == 204
    assert (await client.get(url, headers=auth_headers)).status_code == 404


@pytest.mark.parametrize("category", [True, False])
async def test_one_budget_per_category(
    client: AsyncClient, auth_headers: dict[str, str], food: Category, category: bool
) -> None:
    body = {"amount": "1", "category_id": food.id if category else None}
    await client.post(URL, json=body, headers=auth_headers)

    again = await client.post(URL, json=body, headers=auth_headers)

    assert (again.status_code, again.json()["error"]["code"]) == (409, "budget_exists")


async def test_someone_elses(
    client: AsyncClient,
    session: AsyncSession,
    auth_headers: dict[str, str],
    other_user: User,
) -> None:
    theirs = Category(name="Чуже", user_id=other_user.id)
    session.add(theirs)
    await session.flush()
    refused = await client.post(
        URL, json={"amount": "1", "category_id": theirs.id}, headers=auth_headers
    )
    assert refused.json()["error"]["code"] == "category_not_found"

    from app.db.models import Budget

    budget = Budget(user_id=other_user.id, amount=1, currency="UAH")
    session.add(budget)
    await session.flush()
    url = f"{URL}/{budget.id}"
    for response in (
        await client.get(url, headers=auth_headers),
        await client.patch(url, json={"amount": "2"}, headers=auth_headers),
        await client.delete(url, headers=auth_headers),
    ):
        assert (response.status_code, response.json()["error"]["code"]) == (404, "budget_not_found")


async def test_archived_category(
    client: AsyncClient, session: AsyncSession, auth_headers: dict[str, str], food: Category
) -> None:
    food.is_archived = True
    await session.flush()

    response = await client.post(
        URL, json={"amount": "1", "category_id": food.id}, headers=auth_headers
    )

    assert response.json()["error"]["code"] == "category_archived"


@pytest.mark.parametrize(
    "body",
    [{}, {"amount": "0"}, {"amount": "1.001"}, {"amount": "1", "currency": "uah"}],
)
async def test_invalid_bodies(
    client: AsyncClient, auth_headers: dict[str, str], body: dict[str, str]
) -> None:
    assert (await client.post(URL, json=body, headers=auth_headers)).status_code == 422


async def test_fields_cannot_be_cleared(client: AsyncClient, auth_headers: dict[str, str]) -> None:
    created = await client.post(URL, json={"amount": "1"}, headers=auth_headers)

    response = await client.patch(
        f"{URL}/{created.json()['id']}", json={"amount": None}, headers=auth_headers
    )

    assert response.status_code == 422


async def test_progress(
    client: AsyncClient,
    session: AsyncSession,
    auth_headers: dict[str, str],
    user: User,
    food: Category,
) -> None:
    await client.post(URL, json={"amount": "1000"}, headers=auth_headers)
    await client.post(URL, json={"amount": "100", "category_id": food.id}, headers=auth_headers)
    await spend(session, user, "120", "2025-03-10 12:00", category_id=food.id)

    response = await client.get("/api/v1/analytics/budgets?month=2025-03", headers=auth_headers)

    overall, by_food = response.json()
    assert (overall["category"], overall["spent"], overall["status"]) == (None, "120.00", "ok")
    assert by_food["category"] == {"id": food.id, "name": "Їжа", "icon": "🍞", "color": None}
    assert (by_food["limit"], by_food["remaining"]) == ("100.00", "-20.00")
    assert (by_food["progress"], by_food["status"]) == (1.2, "exceeded")


async def test_progress_of_the_current_month_by_default(
    client: AsyncClient, session: AsyncSession, auth_headers: dict[str, str], user: User
) -> None:
    await client.post(URL, json={"amount": "100"}, headers=auth_headers)
    now = datetime.now(ZoneInfo(user.timezone))
    await spend(session, user, "81", now.strftime("%Y-%m-01 00:00"))

    [item] = (await client.get("/api/v1/analytics/budgets", headers=auth_headers)).json()

    assert (item["progress"], item["status"]) == (0.81, "warning")


@pytest.mark.parametrize("month", ["2025-13", "2025", "1999-01"])
async def test_bad_month(client: AsyncClient, auth_headers: dict[str, str], month: str) -> None:
    response = await client.get(f"/api/v1/analytics/budgets?month={month}", headers=auth_headers)

    assert response.status_code == 422


async def test_requires_a_token(client: AsyncClient) -> None:
    assert (await client.get(URL)).status_code == 401
    assert (await client.get("/api/v1/analytics/budgets")).status_code == 401

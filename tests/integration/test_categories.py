from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Category, Expense, ExpenseSource, User

URL = "/api/v1/categories"


async def add_category(session: AsyncSession, user: User | None, name: str) -> Category:
    category = Category(user_id=user.id if user else None, name=name)
    session.add(category)
    await session.flush()
    return category


async def names(client: AsyncClient, headers: dict[str, str], query: str = "") -> list[str]:
    response = await client.get(URL + query, headers=headers)
    return [category["name"] for category in response.json()]


async def test_list_shows_system_and_own(
    client: AsyncClient,
    session: AsyncSession,
    user: User,
    other_user: User,
    auth_headers: dict[str, str],
) -> None:
    await add_category(session, None, "Системна")
    await add_category(session, user, "Моя")
    await add_category(session, other_user, "Чужа")
    (await add_category(session, user, "Стара")).is_archived = True
    await session.flush()

    assert await names(client, auth_headers) == ["Системна", "Моя"]
    assert await names(client, auth_headers, "?include_archived=true") == [
        "Системна",
        "Моя",
        "Стара",
    ]


async def test_create_and_update(client: AsyncClient, auth_headers: dict[str, str]) -> None:
    body = {"name": "  Кава ", "icon": "☕", "color": "#8D6E63"}
    created = await client.post(URL, json=body, headers=auth_headers)
    assert created.status_code == 201
    assert (created.json()["name"], created.json()["is_system"]) == ("Кава", False)

    url = f"{URL}/{created.json()['id']}"
    updated = await client.patch(url, json={"icon": None}, headers=auth_headers)

    assert (updated.json()["name"], updated.json()["icon"], updated.json()["color"]) == (
        "Кава",
        None,
        "#8D6E63",
    )


@pytest.mark.parametrize("name", ["Моя", "МОЯ", "Системна"])
async def test_names_are_unique(
    client: AsyncClient,
    session: AsyncSession,
    user: User,
    auth_headers: dict[str, str],
    name: str,
) -> None:
    await add_category(session, None, "Системна")
    await add_category(session, user, "Моя")
    other = await add_category(session, user, "Інша")

    created = await client.post(URL, json={"name": name}, headers=auth_headers)
    renamed = await client.patch(f"{URL}/{other.id}", json={"name": name}, headers=auth_headers)

    for response in (created, renamed):
        assert (response.status_code, response.json()["error"]["code"]) == (
            409,
            "category_name_taken",
        )


@pytest.mark.parametrize("method", ["patch", "delete"])
async def test_system_and_foreign_categories_are_protected(
    client: AsyncClient,
    session: AsyncSession,
    other_user: User,
    auth_headers: dict[str, str],
    method: str,
) -> None:
    system = await add_category(session, None, "Системна")
    foreign = await add_category(session, other_user, "Чужа")
    body = {"json": {"name": "x"}} if method == "patch" else {}

    for category, status in ((system, 403), (foreign, 404)):
        response = await client.request(
            method, f"{URL}/{category.id}", headers=auth_headers, **body
        )
        assert response.status_code == status


async def test_delete_archives_only_used_categories(
    client: AsyncClient, session: AsyncSession, user: User, auth_headers: dict[str, str]
) -> None:
    used = await add_category(session, user, "З витратами")
    empty = await add_category(session, user, "Порожня")
    session.add(
        Expense(
            user_id=user.id,
            category_id=used.id,
            amount=Decimal(1),
            currency="UAH",
            source=ExpenseSource.MANUAL_WEB,
        )
    )
    await session.flush()

    for category in (used, empty):
        response = await client.delete(f"{URL}/{category.id}", headers=auth_headers)
        assert response.status_code == 204

    listed = (await client.get(f"{URL}?include_archived=true", headers=auth_headers)).json()
    assert [(c["name"], c["is_archived"]) for c in listed] == [("З витратами", True)]


@pytest.mark.parametrize(
    "body", [{}, {"name": "   "}, {"name": "a", "color": "red"}, {"name": "a", "user_id": 1}]
)
async def test_invalid_body(
    client: AsyncClient, auth_headers: dict[str, str], body: dict[str, object]
) -> None:
    response = await client.post(URL, json=body, headers=auth_headers)
    assert (response.status_code, response.json()["error"]["code"]) == (422, "validation_error")


async def test_requires_authorization(client: AsyncClient) -> None:
    assert (await client.get(URL)).status_code == 401

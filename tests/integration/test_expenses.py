from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Category, Expense, ExpenseSource, Receipt, ReceiptItem, User
from tests.integration.test_models import make_receipt

URL = "/api/v1/expenses"
DAY = datetime(2026, 12, 1, 12, tzinfo=UTC)


async def add_expense(session: AsyncSession, user: User, amount: str, **fields: object) -> Expense:
    values = {"currency": "UAH", "source": ExpenseSource.MANUAL_WEB, "spent_at": DAY} | fields
    expense = Expense(user_id=user.id, amount=Decimal(amount), **values)
    session.add(expense)
    await session.flush()
    return expense


async def add_category(session: AsyncSession, user: User, name: str) -> Category:
    category = Category(user_id=user.id, name=name)
    session.add(category)
    await session.flush()
    return category


async def test_create_expense(client: AsyncClient, auth_headers: dict[str, str]) -> None:
    response = await client.post(URL, json={"amount": "250.5"}, headers=auth_headers)

    assert response.status_code == 201
    body = response.json()
    assert (body["amount"], body["currency"], body["source"]) == ("250.50", "UAH", "manual_web")
    assert datetime.fromisoformat(body["spent_at"]).utcoffset() is not None
    assert body["category"] is None and body["receipt"] is None


async def test_update_and_delete(
    client: AsyncClient, session: AsyncSession, user: User, auth_headers: dict[str, str]
) -> None:
    food = await add_category(session, user, "Їжа")
    fuel = await add_category(session, user, "Пальне")
    expense = await add_expense(session, user, "10", category_id=food.id)
    url = f"{URL}/{expense.id}"

    changes = {"amount": "6.35", "currency": "EUR", "category_id": fuel.id, "merchant": "Lidl"}
    updated = await client.patch(url, json=changes, headers=auth_headers)
    assert updated.status_code == 200
    assert updated.json()["category"]["name"] == "Пальне"
    assert (updated.json()["amount"], updated.json()["currency"]) == ("6.35", "EUR")

    assert (await client.delete(url, headers=auth_headers)).status_code == 204
    assert (await client.get(url, headers=auth_headers)).status_code == 404
    assert (await client.get(URL, headers=auth_headers)).json()["total"] == 0
    await session.refresh(expense)
    assert expense.deleted_at is not None  # kept in the database


async def test_detail_includes_receipt_items(
    client: AsyncClient, session: AsyncSession, user: User, auth_headers: dict[str, str]
) -> None:
    receipt: Receipt = make_receipt(user)
    receipt.items = [
        ReceiptItem(position=2, name="Хліб", total=Decimal("32")),
        ReceiptItem(position=1, name="Молоко", total=Decimal("79.80")),
    ]
    session.add(receipt)
    await session.flush()
    expense = await add_expense(session, user, "111.80", receipt_id=receipt.id)

    body = (await client.get(f"{URL}/{expense.id}", headers=auth_headers)).json()

    assert [item["name"] for item in body["receipt"]["items"]] == ["Молоко", "Хліб"]
    assert body["receipt"]["items"][0]["total"] == "79.80"


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ({}, ["30.00", "20.00", "10.00"]),
        ({"date_from": "2026-12-02T00:00:00+00:00"}, ["30.00", "20.00"]),
        ({"date_to": "2026-12-02T00:00:00+00:00"}, ["10.00"]),
        ({"category_id": ["FOOD", "FUEL"]}, ["20.00", "10.00"]),
        ({"category_id": ["FUEL"]}, ["20.00"]),
        ({"min_amount": "20", "max_amount": "20"}, ["20.00"]),
        ({"source": "receipt"}, ["30.00"]),
        ({"q": "сіль"}, ["10.00"]),
        ({"q": "подарунок"}, ["20.00"]),
        ({"sort": "amount"}, ["10.00", "20.00", "30.00"]),
        ({"sort": "-amount", "size": "2", "page": "2"}, ["10.00"]),
        ({"sort": "spent_at"}, ["10.00", "20.00", "30.00"]),
    ],
)
async def test_list_filters_and_isolation(
    client: AsyncClient,
    session: AsyncSession,
    user: User,
    other_user: User,
    auth_headers: dict[str, str],
    query: dict[str, object],
    expected: list[str],
) -> None:
    food = await add_category(session, user, "Їжа")
    fuel = await add_category(session, user, "Пальне")
    await add_expense(session, user, "10", category_id=food.id, merchant="Сільпо")
    await add_expense(
        session, user, "20", category_id=fuel.id, note="Подарунок", spent_at=DAY + timedelta(1)
    )
    await add_expense(
        session, user, "30", source=ExpenseSource.RECEIPT, spent_at=DAY + timedelta(2)
    )
    await add_expense(session, other_user, "20", merchant="Сільпо", note="Подарунок")
    if "category_id" in query:
        ids = {"FOOD": food.id, "FUEL": fuel.id}
        query = {"category_id": [ids[name] for name in query["category_id"]]}

    response = await client.get(URL, params=query, headers=auth_headers)

    assert response.status_code == 200
    assert [item["amount"] for item in response.json()["items"]] == expected
    assert response.json()["total"] == (3 if "page" in query else len(expected))


@pytest.mark.parametrize("method", ["get", "patch", "delete"])
async def test_foreign_expense_is_not_found(
    client: AsyncClient,
    session: AsyncSession,
    other_user: User,
    auth_headers: dict[str, str],
    method: str,
) -> None:
    expense = await add_expense(session, other_user, "10")
    body = {"json": {"note": "x"}} if method == "patch" else {}

    response = await client.request(method, f"{URL}/{expense.id}", headers=auth_headers, **body)

    assert (response.status_code, response.json()["error"]["code"]) == (404, "expense_not_found")


async def test_category_must_be_usable(
    client: AsyncClient,
    session: AsyncSession,
    user: User,
    other_user: User,
    auth_headers: dict[str, str],
) -> None:
    foreign = await add_category(session, other_user, "Чужа")
    archived = await add_category(session, user, "Стара")
    archived.is_archived = True
    kept = await add_expense(session, user, "10", category_id=archived.id)

    async def post(category_id: int) -> tuple[int, str]:
        body = {"amount": "1", "category_id": category_id}
        response = await client.post(URL, json=body, headers=auth_headers)
        return response.status_code, response.json()["error"]["code"]

    assert await post(foreign.id) == (404, "category_not_found")
    assert await post(archived.id) == (422, "category_archived")
    # Editing an expense that already has the archived category is fine
    body = {"category_id": archived.id, "note": "x"}
    response = await client.patch(f"{URL}/{kept.id}", json=body, headers=auth_headers)
    assert response.status_code == 200


@pytest.mark.parametrize(
    "body",
    [
        {"amount": "0"},
        {"amount": "1.005"},
        {"amount": "1", "currency": "грн"},
        {"amount": "1", "spent_at": "2026-12-01T10:00:00"},  # no timezone
        {"amount": "1", "user_id": 2},
    ],
)
async def test_invalid_body(
    client: AsyncClient, auth_headers: dict[str, str], body: dict[str, object]
) -> None:
    response = await client.post(URL, json=body, headers=auth_headers)
    assert (response.status_code, response.json()["error"]["code"]) == (422, "validation_error")


async def test_list_can_use_the_user_date_index(session: AsyncSession, user: User) -> None:
    await session.execute(text("SET LOCAL enable_seqscan = off"))
    query = (
        "EXPLAIN SELECT * FROM expenses WHERE user_id = :user AND deleted_at IS NULL "
        "ORDER BY spent_at DESC LIMIT 20"
    )
    plan = "\n".join((await session.scalars(text(query), {"user": user.id})).all())
    assert "ix_expenses_user_id_spent_at" in plan

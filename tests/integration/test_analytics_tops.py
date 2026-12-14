from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ReceiptItem, User
from tests.integration.test_analytics import spend
from tests.integration.test_models import make_receipt

URL = "/api/v1/analytics"
MARCH = "date_from=2025-03-01&date_to=2025-03-31"


async def buy(
    session: AsyncSession,
    user: User,
    moment: str,
    *lines: tuple[str, str, str],
    currency: str = "UAH",
    **fields: object,
) -> None:
    """A receipt with (name, quantity, total) lines and its expense."""
    receipt = make_receipt(user, sha256=f"{user.id}{moment}{currency}".ljust(64, "0"))
    receipt.items = [
        ReceiptItem(position=n, name=name, quantity=Decimal(quantity), total=Decimal(total))
        for n, (name, quantity, total) in enumerate(lines, 1)
    ]
    session.add(receipt)
    await session.flush()
    await spend(session, user, "1", moment, currency=currency, receipt_id=receipt.id, **fields)


async def test_top_merchants_join_spellings(
    client: AsyncClient,
    session: AsyncSession,
    auth_headers: dict[str, str],
    user: User,
    other_user: User,
) -> None:
    await spend(session, user, "100", "2025-03-01 00:00", merchant='ТОВ "АТБ-МАРКЕТ"')
    await spend(session, user, "50.01", "2025-03-31 23:59", merchant="АТБ")
    await spend(session, user, "200", "2025-03-05 12:00", merchant="Пекарня")
    await spend(session, user, "10", "2025-03-06 12:00", merchant="ПЕКАРНЯ")
    await spend(session, user, "10", "2025-03-07 12:00", merchant="ПЕКАРНЯ")
    await spend(session, user, "5", "2025-03-07 12:00")  # typed by hand: no shop
    await spend(session, user, "5", "2025-03-07 12:00", merchant="  ")
    await spend(session, user, "999", "2025-04-01 00:00", merchant="АТБ")
    await spend(session, user, "999", "2025-03-07 12:00", merchant="АТБ", currency="EUR")
    await spend(session, user, "999", "2025-03-07 12:00", merchant="АТБ", deleted_at=func.now())
    await spend(session, other_user, "999", "2025-03-07 12:00", merchant="АТБ")

    response = await client.get(f"{URL}/top-merchants?{MARCH}", headers=auth_headers)

    assert response.json() == [
        {"merchant": "ПЕКАРНЯ", "total": "220.00", "visits": 3, "avg_check": "73.33"},
        {"merchant": "АТБ", "total": "150.01", "visits": 2, "avg_check": "75.01"},
    ]
    first = await client.get(f"{URL}/top-merchants?{MARCH}&limit=1", headers=auth_headers)
    assert [row["merchant"] for row in first.json()] == ["ПЕКАРНЯ"]


async def test_top_items(
    client: AsyncClient,
    session: AsyncSession,
    auth_headers: dict[str, str],
    user: User,
    other_user: User,
) -> None:
    await buy(session, user, "2025-03-01 10:00", ("Молоко  2,5%", "1", "40"), ("Сир", "1", "200"))
    await buy(session, user, "2025-03-02 10:00", ("молоко 2,5% ", "2", "80"))
    await buy(session, user, "2025-03-03 10:00", ("молоко 2,5% ", "1", "40"), ("Знижка", "1", "-5"))
    await buy(session, user, "2025-04-01 10:00", ("Ікра", "1", "999"))
    await buy(session, user, "2025-03-04 10:00", ("Ікра", "1", "999"), currency="EUR")
    await buy(session, user, "2025-03-05 10:00", ("Ікра", "1", "999"), deleted_at=func.now())
    await buy(session, other_user, "2025-03-06 10:00", ("Ікра", "1", "999"))

    by_money = await client.get(f"{URL}/top-items?{MARCH}", headers=auth_headers)
    by_count = await client.get(f"{URL}/top-items?{MARCH}&sort=count&limit=1", headers=auth_headers)

    assert by_money.json() == [
        {"name": "Сир", "total": "200.00", "quantity": "1.000", "count": 1},
        {"name": "молоко 2,5% ", "total": "160.00", "quantity": "4.000", "count": 3},
    ]
    assert [row["count"] for row in by_count.json()] == [3]


@pytest.mark.parametrize("path", ["top-merchants", "top-items"])
async def test_empty_and_protected(
    client: AsyncClient, auth_headers: dict[str, str], path: str
) -> None:
    assert (await client.get(f"{URL}/{path}?{MARCH}", headers=auth_headers)).json() == []
    assert (await client.get(f"{URL}/{path}?{MARCH}")).status_code == 401


@pytest.mark.parametrize(
    ("query", "code"),
    [
        ("top-merchants?date_from=2025-01-02&date_to=2025-01-01", "invalid_date_range"),
        ("top-items?date_from=2025-01-02&date_to=2025-01-01", "invalid_date_range"),
        (f"top-merchants?{MARCH}&limit=0", "validation_error"),
        (f"top-items?{MARCH}&limit=101", "validation_error"),
        (f"top-items?{MARCH}&sort=name", "validation_error"),
    ],
)
async def test_bad_parameters(
    client: AsyncClient, auth_headers: dict[str, str], query: str, code: str
) -> None:
    response = await client.get(f"{URL}/{query}", headers=auth_headers)

    assert (response.status_code, response.json()["error"]["code"]) == (422, code)

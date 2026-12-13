import csv
import io

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User
from tests.integration.test_expenses import add_category, add_expense

URL = "/api/v1/expenses/export.csv"


def rows(content: bytes) -> list[list[str]]:
    return list(csv.reader(io.StringIO(content.decode("utf-8-sig")), delimiter=";"))


async def test_export(
    client: AsyncClient,
    session: AsyncSession,
    user: User,
    other_user: User,
    auth_headers: dict[str, str],
) -> None:
    user.timezone = "Europe/Bratislava"  # UTC+1 in December
    food = await add_category(session, user, "Їжа")
    await add_expense(
        session, user, "6.35", currency="EUR", category_id=food.id, merchant="Lidl; a.s."
    )
    await add_expense(session, user, "10", note='=HYPERLINK("http://evil")\nдругий рядок')
    await add_expense(session, other_user, "99")

    response = await client.get(URL, params={"sort": "amount"}, headers=auth_headers)

    assert response.status_code == 200
    assert response.headers["content-type"] == "text/csv; charset=utf-8"
    assert "expenses.csv" in response.headers["content-disposition"]
    assert response.content.startswith(b"\xef\xbb\xbf")
    assert rows(response.content) == [
        ["Дата", "Сума", "Валюта", "Категорія", "Магазин", "Нотатка", "Джерело"],
        ["2026-12-01 13:00", "6,35", "EUR", "Їжа", "Lidl; a.s.", "", "Веб"],
        [
            "2026-12-01 13:00",
            "10,00",
            "UAH",
            "",
            "",
            '\'=HYPERLINK("http://evil")\nдругий рядок',
            "Веб",
        ],
    ]


async def test_export_uses_the_list_filters(
    client: AsyncClient, session: AsyncSession, user: User, auth_headers: dict[str, str]
) -> None:
    await add_expense(session, user, "10")
    await add_expense(session, user, "20")

    response = await client.get(URL, params={"min_amount": "15"}, headers=auth_headers)

    assert [row[1] for row in rows(response.content)[1:]] == ["20,00"]


async def test_export_requires_authorization(client: AsyncClient) -> None:
    assert (await client.get(URL)).status_code == 401

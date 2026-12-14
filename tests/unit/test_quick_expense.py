from datetime import date
from decimal import Decimal

import pytest

from app.bot.inputs import ParsedExpense, parse_quick_expense
from app.services.categorizer import guess_from_note


def expense(
    amount: str,
    note: str | None = None,
    currency: str | None = None,
    days_ago: int = 0,
    day: date | None = None,
) -> ParsedExpense:
    return ParsedExpense(Decimal(amount), currency, note, days_ago, day)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("250 кава", expense("250", "кава")),
        ("250", expense("250")),
        ("  250   кава з молоком ", expense("250", "кава з молоком")),
        ("1200.50 продукти сільпо", expense("1200.50", "продукти сільпо")),
        ("1200,50 продукти", expense("1200.50", "продукти")),
        ("1 200 оренда", expense("1200", "оренда")),
        ("12 500,75 ноутбук", expense("12500.75", "ноутбук")),
        ("45,5$ netflix", expense("45.5", "netflix", "USD")),
        ("$45 netflix", expense("45", "netflix", "USD")),
        ("80 грн хліб", expense("80", "хліб", "UAH")),
        ("80грн", expense("80", currency="UAH")),
        ("80₴ хліб", expense("80", "хліб", "UAH")),
        ("6.35 EUR lidl", expense("6.35", "lidl", "EUR")),
        ("3€ кава", expense("3", "кава", "EUR")),
        ("20 zł parking", expense("20", "parking", "PLN")),
        ("99 Kč pivo", expense("99", "pivo", "CZK")),
        ("250 gym", expense("250", "gym")),
        ("100 гривеники", expense("100", "гривеники")),
        ("вчора 300 таксі", expense("300", "таксі", days_ago=1)),
        ("Позавчора 40 метро", expense("40", "метро", days_ago=2)),
        ("300 таксі вчора", expense("300", "таксі", days_ago=1)),
        ("сьогодні 15", expense("15")),
        ("07.12.2026 90 аптека", expense("90", "аптека", day=date(2026, 12, 7))),
        ("90 аптека 7.12.2026", expense("90", "аптека", day=date(2026, 12, 7))),
        ("12.12 кава", expense("12.12", "кава")),
    ],
)
def test_parsed(text: str, expected: ParsedExpense) -> None:
    assert parse_quick_expense(text) == expected


@pytest.mark.parametrize(
    "text",
    ["", "привіт", "кава 250", "0 кава", "-5 кава", "1.234 кава", "250кава", "вчора",
     "99999999999 яхта", "31.02.2026 10 кава"],
)  # fmt: skip
def test_not_an_expense(text: str) -> None:
    assert parse_quick_expense(text) is None


@pytest.mark.parametrize(
    ("note", "category"),
    [
        ("кава", "Кафе та ресторани"),
        ("продукти сільпо", "Продукти"),
        ("таксі додому", "Транспорт"),
        ("netflix", "Підписки"),
        ("квиток в кіно", "Транспорт"),  # the first keyword wins
        ("поскока", None),
    ],
)
def test_category_from_note(note: str, category: str | None) -> None:
    assert guess_from_note(note) == category

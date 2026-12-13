from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from app.receipts import parser

FIXTURES = Path(__file__).parents[1] / "fixtures" / "receipts"
TODAY = date(2026, 12, 13)


def parse_fixture(name: str) -> parser.ParsedText:
    return parser.parse((FIXTURES / f"{name}.txt").read_text(), today=TODAY)


def money(*values: str) -> list[Decimal]:
    return [Decimal(value) for value in values]


@pytest.mark.parametrize(
    ("name", "merchant", "total", "currency", "moment", "item_totals"),
    [
        # The large total was read as 6,30: the card and subtotal lines outvote it
        ("sk_lidl_1", "Lidl", "6.35", "EUR", "2026-12-12 12:19:41", ["6.35"]),
        # ...here as "23m"
        (
            "sk_coop_1",
            "COOP Jednota",
            "23.22",
            "EUR",
            "2026-12-10 12:00:00",
            ["1.49", "3.29", "17.99", "0.30", "0.15"],
        ),
        # ...here as "124", and one item price is unreadable
        ("sk_lidl_2", "Lidl", "11.24", "EUR", "2026-12-10 18:08:41", ["9.99"]),
        ("synthetic_ua_fiscal", "АТБ", "115.30", "UAH", "2026-12-12 14:05:33",
         ["79.80", "32.00", "3.50"]),
        ("synthetic_bank_screenshot", "Сільпо", "1250.40", "UAH", "2026-12-12 12:39:00", []),
        ("synthetic_pl", "Biedronka", "11.48", "PLN", "2026-12-11 09:15:00", ["6.98", "4.50"]),
    ],
)  # fmt: skip
def test_fixtures(
    name: str, merchant: str, total: str, currency: str, moment: str, item_totals: list[str]
) -> None:
    receipt = parse_fixture(name).receipt

    assert parse_fixture(name).is_receipt
    assert (receipt.merchant, receipt.total, receipt.currency) == (
        merchant,
        Decimal(total),
        currency,
    )
    assert receipt.purchased_at is not None
    assert receipt.purchased_at.replace(tzinfo=None) == datetime.fromisoformat(moment)
    assert [item.total for item in receipt.items] == money(*item_totals)


def test_confidence_reflects_how_well_the_figures_agree() -> None:
    assert parse_fixture("sk_coop_1").receipt.confidence == 1.0
    assert parse_fixture("sk_lidl_2").receipt.confidence == 0.7  # items do not add up
    assert parse_fixture("synthetic_bank_screenshot").receipt.confidence == 0.5  # one source


def test_item_details_and_names() -> None:
    [chicken] = parse_fixture("sk_lidl_1").receipt.items
    assert (chicken.name, chicken.quantity, chicken.unit_price) == (
        "Kuracie prsia XXL",
        Decimal("1.414"),
        Decimal("4.49"),
    )


def test_timezone_follows_the_currency() -> None:
    receipt = parse_fixture("sk_lidl_1").receipt
    assert receipt.purchased_at is not None
    assert receipt.purchased_at.tzinfo == ZoneInfo("Europe/Bratislava")


@pytest.mark.parametrize("printed", ["12.12.2024", "01.01.2027"])
def test_stale_or_future_date_needs_checking(printed: str) -> None:
    text = f"КАРТКА 10,00 грн\nСУМА 10,00\n{printed} 10:00"
    assert parser.parse(text, today=TODAY).receipt.confidence == 0.5


def test_unknown_country_leaves_currency_and_timezone_open() -> None:
    receipt = parser.parse("TOTAL 10.00\n2026-12-01 10:00", today=TODAY).receipt
    assert receipt.currency is None and receipt.confidence == 0.5
    assert receipt.purchased_at is not None and receipt.purchased_at.tzinfo is None


@pytest.mark.parametrize(
    "text",
    ["", "Кіт спить на дивані", "Meeting at 12.12.2026 10:00", "Room 101, floor 2.50 m"],
)
def test_not_a_receipt(text: str) -> None:
    assert not parser.parse(text, today=TODAY).is_receipt


def test_amounts_skip_dates_and_quantities() -> None:
    line = "12.12.2026 1,414 kg 1 234,56 -0,50 6.35"
    assert parser.amounts(line) == money("1234.56", "-0.50", "6.35")

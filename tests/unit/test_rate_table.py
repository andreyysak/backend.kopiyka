from datetime import date
from decimal import Decimal

from app.rates.table import RateTable

ROWS = [
    (date(2026, 12, 10), "USD", Decimal("41.00")),
    (date(2026, 12, 12), "USD", Decimal("42.00")),
    (date(2026, 12, 12), "EUR", Decimal("48.00")),
]


def test_the_rate_of_the_day_else_the_last_one_before() -> None:
    table = RateTable(ROWS)

    assert table.rate("USD", date(2026, 12, 12)) == Decimal("42.00")
    assert table.rate("USD", date(2026, 12, 11)) == Decimal("41.00")  # no publication that day
    assert table.rate("USD", date(2026, 12, 20)) == Decimal("42.00")  # today, not published yet


def test_before_the_first_rate_the_first_one_is_used() -> None:
    assert RateTable(ROWS).rate("USD", date(2026, 1, 1)) == Decimal("41.00")


def test_hryvnia_is_one_and_unknown_currency_has_no_rate() -> None:
    table = RateTable(ROWS)

    assert table.rate("UAH", date(2026, 12, 12)) == 1
    assert table.rate("XXX", date(2026, 12, 12)) is None
    assert RateTable([]).rate("USD", date(2026, 12, 12)) is None


def test_conversion_to_hryvnia_and_across_two_currencies() -> None:
    table = RateTable(ROWS)
    day = date(2026, 12, 12)

    assert table.convert(Decimal("10"), "USD", "UAH", day) == Decimal("420.00")
    assert table.convert(Decimal("480"), "UAH", "EUR", day) == Decimal("10.00")
    assert table.convert(Decimal("48"), "USD", "EUR", day) == Decimal("42.00")  # 48 * 42 / 48


def test_amounts_are_rounded_to_cents_half_up() -> None:
    table = RateTable([(date(2026, 12, 12), "EUR", Decimal("48.00"))])

    assert table.convert(Decimal("100.00"), "UAH", "EUR", date(2026, 12, 12)) == Decimal("2.08")
    assert table.convert(Decimal("0.24"), "UAH", "EUR", date(2026, 12, 12)) == Decimal("0.01")


def test_same_currency_needs_no_rate_and_a_missing_rate_gives_none() -> None:
    table = RateTable([])
    day = date(2026, 12, 12)

    assert table.convert(Decimal("5.00"), "PLN", "PLN", day) == Decimal("5.00")
    assert table.convert(Decimal("5.00"), "PLN", "UAH", day) is None
    assert table.convert(Decimal("5.00"), "UAH", "PLN", day) is None

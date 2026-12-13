from datetime import UTC, datetime
from decimal import Decimal

import pytest

from app.bot.inputs import parse_amount, parse_moment


@pytest.mark.parametrize(
    ("text", "amount", "currency"),
    [
        ("250", "250", None),
        (" 1 250,40 ", "1250.40", None),
        ("6.35 eur", "6.35", "EUR"),
        ("80 грн", "80", "UAH"),
        ("12,5€", "12.5", "EUR"),
    ],
)
def test_amount(text: str, amount: str, currency: str | None) -> None:
    assert parse_amount(text) == (Decimal(amount), currency)


@pytest.mark.parametrize("text", ["", "abc", "0", "-5", "1.234", "99999999999", "5 рублів"])
def test_bad_amount(text: str) -> None:
    assert parse_amount(text) is None


def test_moment() -> None:
    previous = datetime(2026, 12, 1, 12, 30, tzinfo=UTC)

    exact = parse_moment("07.12.2025 14:32", "Europe/Kyiv", previous)
    day_only = parse_moment("07.12.2025", "Europe/Kyiv", previous)

    assert exact is not None and exact.astimezone(UTC).hour == 12
    assert day_only is not None and (day_only.hour, day_only.minute) == (14, 30)
    assert parse_moment("07.12.2099", "Europe/Kyiv", previous) is None
    assert parse_moment("tomorrow", "Europe/Kyiv", previous) is None

from datetime import date
from decimal import Decimal

import pytest

from app.bot.reports import report
from app.bot.routers.reports import split_icon
from app.repositories.analytics import CategoryTotal
from app.services.analytics import Period, Summary, period_dates, previous_dates


def day(text: str) -> date:
    return date.fromisoformat(text)


@pytest.mark.parametrize(
    ("period", "today", "current", "previous"),
    [
        (Period.DAY, "2026-12-14", ("2026-12-14", "2026-12-15"), ("2026-12-13", "2026-12-14")),
        (Period.DAY, "2027-01-01", ("2027-01-01", "2027-01-02"), ("2026-12-31", "2027-01-01")),
        # 14.12.2026 is a Monday, 20.12 a Sunday
        (Period.WEEK, "2026-12-14", ("2026-12-14", "2026-12-21"), ("2026-12-07", "2026-12-08")),
        (Period.WEEK, "2026-12-20", ("2026-12-14", "2026-12-21"), ("2026-12-07", "2026-12-14")),
        (Period.MONTH, "2026-12-14", ("2026-12-01", "2027-01-01"), ("2026-11-01", "2026-11-15")),
        (Period.MONTH, "2027-01-31", ("2027-01-01", "2027-02-01"), ("2026-12-01", "2027-01-01")),
        # February is shorter than what has passed of March
        (Period.MONTH, "2027-03-31", ("2027-03-01", "2027-04-01"), ("2027-02-01", "2027-03-01")),
    ],
)
def test_periods(
    period: Period, today: str, current: tuple[str, str], previous: tuple[str, str]
) -> None:
    assert period_dates(period, day(today)) == (day(current[0]), day(current[1]))
    assert previous_dates(period, day(today)) == (day(previous[0]), day(previous[1]))


def summary(**changes: object) -> Summary:
    values = {
        "date_from": day("2026-12-01"),
        "date_to": day("2026-12-31"),
        "currency": "UAH",
        "total": Decimal("200.00"),
        "count": 3,
        "receipts_count": 1,
        "previous_from": day("2026-11-01"),
        "previous_to": day("2026-11-14"),
        "previous_total": Decimal("160.00"),
        "change_pct": Decimal("25.0"),
        "categories": [],
        "other_currencies": {},
    }
    return Summary(**(values | changes))  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("change", "shown"),
    [
        (Decimal("25.0"), "▲ 25,0% проти 01.11 – 14.11 (160,00 ₴)"),
        (Decimal("-12.5"), "▼ 12,5%"),
        (Decimal("0.0"), "= 0,0%"),
        (None, "За 01.11 – 14.11 витрат не було"),
    ],
)
def test_comparison_line(change: Decimal | None, shown: str) -> None:
    assert shown in report(Period.MONTH, summary(change_pct=change))


def test_report_shows_the_top_five_and_other_currencies() -> None:
    rows = [CategoryTotal(n, f"Кат{n}", "🛒", None, Decimal(40), 1) for n in range(1, 6)]
    rows.append(CategoryTotal(6, "Шоста", None, None, Decimal(1), 1))
    text = report(Period.MONTH, summary(categories=rows, other_currencies={"EUR": Decimal("6.35")}))

    assert "🛒 Кат1 — 40,00 ₴ (20%)" in text and "Шоста" not in text
    assert "Інші валюти: 6,35 €" in text


def test_uncategorised_row() -> None:
    row = CategoryTotal(None, None, None, None, Decimal(200), 3)

    assert "Без категорії — 200,00 ₴ (100%)" in report(Period.DAY, summary(categories=[row]))


@pytest.mark.parametrize(
    ("text", "icon", "name"),
    [
        ("🐶 Собака", "🐶", "Собака"),
        ("  Собака  і кіт ", None, "Собака і кіт"),
        ("Дім ремонт", None, "Дім ремонт"),
        ("🐶", None, "🐶"),
    ],
)
def test_split_icon(text: str, icon: str | None, name: str) -> None:
    assert split_icon(text) == (icon, name)

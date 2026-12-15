from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Category, Expense, ExpenseSource, User
from app.services.analytics import AnalyticsService, Period
from tests.integration.test_models import make_receipt

KYIV = ZoneInfo("Europe/Kyiv")


async def spend(
    session: AsyncSession,
    user: User,
    amount: str,
    moment: str,
    currency: str = "UAH",
    **fields: object,
) -> Expense:
    expense = Expense(
        user_id=user.id,
        amount=Decimal(amount),
        currency=currency,
        # No rates here: only the user's own currency has a base sum, like after the migration
        amount_base=Decimal(amount) if currency == user.default_currency else None,
        spent_at=datetime.fromisoformat(moment).replace(tzinfo=KYIV),
        source=ExpenseSource.MANUAL_BOT,
        **fields,
    )
    session.add(expense)
    await session.flush()
    return expense


async def test_month_summary(session: AsyncSession, user: User, other_user: User) -> None:
    food = Category(name="Їжа", icon="🍞")
    session.add(food)
    receipt = make_receipt(user)
    session.add(receipt)
    await session.flush()

    await spend(session, user, "100", "2026-12-01 00:00", category_id=food.id)
    await spend(session, user, "50", "2026-12-31 23:59", receipt_id=receipt.id)
    await spend(session, user, "7", "2026-12-05 10:00", currency="EUR")
    await spend(session, user, "80", "2026-11-10 10:00")
    await spend(session, user, "999", "2026-11-20 10:00")  # later than the compared stretch
    await spend(session, user, "999", "2027-01-01 00:00")  # next month
    await spend(session, user, "999", "2026-12-03 10:00", deleted_at=func.now())
    await spend(session, other_user, "999", "2026-12-03 10:00")

    found = await AnalyticsService(session).summary(user, Period.MONTH, date(2026, 12, 14))

    assert (found.total, found.count, found.receipts_count) == (Decimal(150), 2, 1)
    assert (found.date_from, found.date_to) == (date(2026, 12, 1), date(2026, 12, 31))
    assert (found.previous_total, found.change_pct) == (Decimal(80), Decimal("87.5"))
    assert [(row.name, row.total, row.count) for row in found.categories] == [
        ("Їжа", Decimal(100), 1),
        (None, Decimal(50), 1),
    ]
    assert found.other_currencies == {"EUR": Decimal(7)}


@pytest.mark.parametrize(
    ("timezone", "total"),
    [("Europe/Kyiv", Decimal(10)), ("America/New_York", Decimal(0))],
)
async def test_a_day_is_the_users_day(
    session: AsyncSession, user: User, timezone: str, total: Decimal
) -> None:
    await spend(session, user, "10", "2026-12-14 00:30")  # still 13.12 in New York
    user.timezone = timezone

    found = await AnalyticsService(session).summary(user, Period.DAY, date(2026, 12, 14))

    assert found.total == total


async def test_day_of_the_clock_change(session: AsyncSession, user: User) -> None:
    # 25.10.2026 has 25 hours in Kyiv
    await spend(session, user, "1", "2026-10-25 00:00")
    await spend(session, user, "2", "2026-10-25 23:59")
    await spend(session, user, "4", "2026-10-26 00:00")

    found = await AnalyticsService(session).summary(user, Period.DAY, date(2026, 10, 25))

    assert found.total == Decimal(3)


async def test_nothing_spent(session: AsyncSession, user: User) -> None:
    found = await AnalyticsService(session).summary(user, Period.WEEK)

    assert (found.total, found.count, found.change_pct) == (Decimal(0), 0, None)
    assert found.categories == [] and found.other_currencies == {}

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Budget, Category, Expense, ExpenseSource, User
from app.services.budgets import BudgetService, BudgetStatus
from tests.integration.test_models import make_user


def spend(
    user: User,
    amount: str,
    at: datetime,
    *,
    category: Category | None = None,
    currency: str = "UAH",
) -> Expense:
    return Expense(
        user_id=user.id,
        category_id=category.id if category else None,
        amount=Decimal(amount),
        currency=currency,
        amount_base=Decimal(amount) if currency == user.default_currency else None,
        spent_at=at,
        source=ExpenseSource.MANUAL_BOT,
    )


async def test_progress_uses_the_users_month(session: AsyncSession) -> None:
    user = await make_user(session)  # Europe/Kyiv, UTC+2 in December
    food = Category(user_id=user.id, name="Їжа")
    session.add(food)
    await session.flush()
    session.add_all(
        [
            Budget(user_id=user.id, amount=Decimal(1000), currency="UAH"),
            Budget(user_id=user.id, category_id=food.id, amount=Decimal(100), currency="UAH"),
        ]
    )
    session.add_all(
        [
            # 30 Nov 22:30 UTC is already 1 December in Kyiv
            spend(user, "90", datetime(2026, 11, 30, 22, 30, tzinfo=UTC), category=food),
            # 31 Dec 22:30 UTC is already January in Kyiv
            spend(user, "500", datetime(2026, 12, 31, 22, 30, tzinfo=UTC), category=food),
            spend(user, "760", datetime(2026, 12, 15, tzinfo=UTC)),
            spend(user, "999", datetime(2026, 12, 15, tzinfo=UTC), currency="USD"),
        ]
    )
    await session.flush()

    overall, by_food = await BudgetService(session).get_budget_progress(user, date(2026, 12, 9))

    assert (overall.spent, overall.remaining) == (Decimal("850.00"), Decimal("150.00"))
    assert (overall.progress, overall.status) == (Decimal("0.85"), BudgetStatus.WARNING)
    assert (by_food.spent, by_food.status) == (Decimal("90.00"), BudgetStatus.WARNING)


@pytest.mark.parametrize(
    ("spent", "status"),
    [
        ("79.99", BudgetStatus.OK),
        ("80", BudgetStatus.WARNING),
        ("100", BudgetStatus.WARNING),
        ("100.01", BudgetStatus.EXCEEDED),
    ],
)
async def test_status_thresholds(session: AsyncSession, spent: str, status: BudgetStatus) -> None:
    user = await make_user(session)
    session.add(Budget(user_id=user.id, amount=Decimal(100), currency="UAH"))
    session.add(spend(user, spent, datetime(2026, 12, 15, tzinfo=UTC)))
    await session.flush()

    [progress] = await BudgetService(session).get_budget_progress(user, date(2026, 12, 1))

    assert progress.status == status


async def test_only_one_overall_budget(session: AsyncSession) -> None:
    user = await make_user(session)
    session.add_all([Budget(user_id=user.id, amount=Decimal(1), currency="UAH") for _ in range(2)])
    with pytest.raises(IntegrityError, match="uq_budgets_user_id_category_id_period"):
        await session.flush()

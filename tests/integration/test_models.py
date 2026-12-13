from decimal import Decimal

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Category, Expense, ExpenseSource, User


async def make_user(session: AsyncSession, telegram_id: int = 1) -> User:
    user = User(telegram_id=telegram_id)
    session.add(user)
    await session.flush()
    return user


def make_expense(user: User, amount: str = "10.50") -> Expense:
    return Expense(
        user_id=user.id, amount=Decimal(amount), currency="UAH", source=ExpenseSource.MANUAL_BOT
    )


async def test_defaults_are_loaded_after_insert(session: AsyncSession) -> None:
    user = await make_user(session)
    assert (user.timezone, user.default_currency, user.is_active) == ("Europe/Kyiv", "UAH", True)
    expense = make_expense(user)
    session.add(expense)
    await session.commit()
    assert expense.spent_at.tzinfo is not None
    assert expense.created_at is not None


@pytest.mark.parametrize("amount", ["0", "-1"])
async def test_amount_must_be_positive(session: AsyncSession, amount: str) -> None:
    session.add(make_expense(await make_user(session), amount))
    with pytest.raises(IntegrityError, match="ck_expenses_amount_positive"):
        await session.flush()


@pytest.mark.parametrize("owned", [True, False])
async def test_category_name_is_unique_per_owner(session: AsyncSession, owned: bool) -> None:
    user_id = (await make_user(session)).id if owned else None
    session.add(Category(user_id=user_id, name="Тест"))
    await session.flush()
    session.add(Category(user_id=user_id, name="Тест"))
    with pytest.raises(IntegrityError, match="uq_categories_user_id_name"):
        await session.flush()

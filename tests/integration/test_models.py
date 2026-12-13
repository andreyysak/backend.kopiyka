from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    Category,
    Expense,
    ExpenseSource,
    Receipt,
    ReceiptItem,
    ReceiptSource,
    ReceiptStatus,
    User,
)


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


def make_receipt(user: User, sha256: str = "a" * 64) -> Receipt:
    return Receipt(
        user_id=user.id,
        source=ReceiptSource.WEB,
        storage_key="receipts/2026/12/x.jpg",
        mime_type="image/jpeg",
        size_bytes=1,
        sha256=sha256,
    )


async def test_deleting_a_receipt_removes_items_and_unlinks_expense(session: AsyncSession) -> None:
    user = await make_user(session)
    receipt = make_receipt(user)
    receipt.items = [ReceiptItem(position=1, name="Хліб", total=Decimal("32.00"))]
    session.add(receipt)
    await session.flush()
    assert (receipt.status, receipt.attempts) == (ReceiptStatus.PENDING, 0)
    expense = make_expense(user)
    expense.receipt_id = receipt.id
    session.add(expense)
    await session.flush()

    await session.delete(receipt)
    await session.flush()

    assert await session.scalar(select(func.count()).select_from(ReceiptItem)) == 0
    await session.refresh(expense)
    assert expense.receipt_id is None


async def test_same_file_is_unique_per_user(session: AsyncSession) -> None:
    user = await make_user(session)
    session.add(make_receipt(user))
    session.add(make_receipt(await make_user(session, telegram_id=2)))  # other user: fine
    await session.flush()
    session.add(make_receipt(user))
    with pytest.raises(IntegrityError, match="uq_receipts_user_id_sha256"):
        await session.flush()

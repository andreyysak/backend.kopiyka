from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import delete, pool
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core.config import get_settings
from app.db.models import Category, Expense, ExpenseSource, Receipt, ReceiptStatus, User
from app.db.session import create_sessionmaker
from app.repositories.categories import CategoryRepository
from app.repositories.expenses import ExpenseFilters, ExpenseRepository, ExpenseSort
from app.repositories.receipts import ReceiptRepository
from app.repositories.users import UserRepository
from app.scripts.seed import DEFAULT_CATEGORIES, seed_categories
from tests.integration.test_models import make_receipt, make_user

DAY = datetime(2026, 12, 1, 12, tzinfo=UTC)


async def test_upsert_from_telegram_updates_instead_of_duplicating(session: AsyncSession) -> None:
    users = UserRepository(session)
    first = await users.upsert_from_telegram(7, username="old", language_code="uk")
    second = await users.upsert_from_telegram(7, username="new")
    assert second.id == first.id
    assert (second.username, second.language_code) == ("new", "uk")
    assert await users.get_by_telegram_id(7) is second


async def test_seed_is_idempotent_and_visible_to_users(session: AsyncSession) -> None:
    user = await make_user(session)
    other = await make_user(session, telegram_id=2)
    categories = CategoryRepository(session)
    await seed_categories(session)
    assert await seed_categories(session) == 0

    own = await categories.add(Category(user_id=user.id, name="Моє"))
    await categories.add(Category(user_id=user.id, name="Старе", is_archived=True))

    names = [category.name for category in await categories.list_for_user(user.id)]
    assert len(names) == len(DEFAULT_CATEGORIES) + 1 and "Старе" not in names
    assert len(await categories.list_for_user(user.id, include_archived=True)) == len(names) + 1
    assert await categories.get_for_user(own.id, other.id) is None


def expense(user: User, amount: str, days: int, **fields: object) -> Expense:
    return Expense(
        user_id=user.id,
        amount=Decimal(amount),
        currency="UAH",
        spent_at=DAY + timedelta(days=days),
        source=ExpenseSource.MANUAL_WEB,
        **fields,
    )


@pytest.mark.parametrize(
    ("filters", "expected"),
    [
        (ExpenseFilters(), ["30.00", "20.00", "10.00"]),
        (ExpenseFilters(date_from=DAY + timedelta(days=1)), ["30.00", "20.00"]),
        (ExpenseFilters(date_to=DAY + timedelta(days=1)), ["10.00"]),
        (ExpenseFilters(min_amount=Decimal(20), max_amount=Decimal(20)), ["20.00"]),
        (ExpenseFilters(source=ExpenseSource.RECEIPT), []),
        (ExpenseFilters(q="сіль"), ["10.00"]),
        (ExpenseFilters(q="100%"), ["20.00"]),  # % is literal, not a wildcard
    ],
)
async def test_expense_filters(
    session: AsyncSession, filters: ExpenseFilters, expected: list[str]
) -> None:
    user = await make_user(session)
    other = await make_user(session, telegram_id=2)
    session.add_all(
        [
            expense(user, "10", 0, merchant="Сільпо"),
            expense(user, "20", 1, note="знижка 100%"),
            expense(user, "30", 2),
            expense(user, "40", 1, deleted_at=DAY),
            expense(other, "50", 1),
        ]
    )
    await session.flush()

    items, total = await ExpenseRepository(session).search(user.id, filters)

    assert [str(item.amount) for item in items] == expected
    assert total == len(expected)


async def test_expense_pages_and_ownership(session: AsyncSession) -> None:
    user = await make_user(session)
    session.add_all([expense(user, str(n), n) for n in (1, 2, 3)])
    await session.flush()
    repository = ExpenseRepository(session)

    items, total = await repository.search(user.id, sort=ExpenseSort.AMOUNT_ASC, page=2, size=2)

    assert ([item.amount for item in items], total) == ([Decimal("3.00")], 3)
    assert await repository.get_for_user(items[0].id, user.id + 1) is None
    found = await repository.get_for_user(items[0].id, user.id)
    assert found is not None and found.receipt is None and found.category is None


async def test_two_workers_never_claim_the_same_receipt(schema: None) -> None:
    """Needs real commits and two connections, so it cleans up after itself."""
    engine = create_async_engine(get_settings().database_url, poolclass=pool.NullPool)
    sessions = create_sessionmaker(engine)
    async with sessions() as session, session.begin():
        user = await make_user(session, telegram_id=999_001)
        receipts = [make_receipt(user, sha256=char * 64) for char in "ab"]
        for age, receipt in zip((2, 1), receipts, strict=True):
            receipt.created_at = DAY - timedelta(days=age)
        session.add_all(receipts)
    try:
        async with sessions() as first, sessions() as second, sessions() as third:
            claimed_first = await ReceiptRepository(first).claim_next_pending()
            # The first transaction is still open: its row is skipped, not waited for
            claimed_second = await ReceiptRepository(second).claim_next_pending()
            claimed_third = await ReceiptRepository(third).claim_next_pending()
            assert claimed_first is not None and claimed_second is not None
            assert [claimed_first.id, claimed_second.id] == [r.id for r in receipts]
            assert claimed_third is None
            assert (claimed_first.status, claimed_first.attempts) == (ReceiptStatus.PROCESSING, 1)
    finally:
        async with sessions() as session, session.begin():
            await session.execute(delete(Receipt).where(Receipt.user_id == user.id))
            await session.execute(delete(User).where(User.id == user.id))
        await engine.dispose()

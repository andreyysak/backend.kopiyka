from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from app.db.models import (
    BankTransaction,
    Category,
    Expense,
    ExpenseSource,
    Receipt,
    ReceiptStatus,
    User,
)
from app.receipts.extractors.base import ExtractedItem, ExtractedReceipt
from app.receipts.pipeline import RecognitionPipeline
from app.receipts.storage import LocalStorage
from app.receipts.worker import ReceiptWorker
from app.services.expenses import ExpenseService
from app.services.matching import MATCH_WINDOW, PurchaseMatcher
from tests.integration.test_models import make_receipt
from tests.integration.test_monobank_sync import BLACK, FakeBank, make_sync, operation

PAID = datetime(2026, 12, 12, 11, 19, tzinfo=UTC)
PAID_TS = int(PAID.timestamp())
SHOP = ExtractedReceipt(
    merchant="Сільпо",
    purchased_at=PAID.replace(tzinfo=None) + timedelta(minutes=4),  # printed local time = UTC here
    total=Decimal("125.50"),
    currency="UAH",
    items=[
        ExtractedItem(
            name="Хліб", quantity=Decimal(1), unit_price=Decimal("25.50"), total=Decimal("25.50")
        )
    ],
    fiscal_number="FN1",
    confidence=1.0,
    raw_text="x",
)


class Fake:
    name = "qr"

    def __init__(self, result: ExtractedReceipt) -> None:
        self.result = result

    async def extract(self, file: bytes, mime_type: str) -> ExtractedReceipt | None:
        return self.result


@pytest.fixture
def storage(tmp_path: Path) -> LocalStorage:
    return LocalStorage(tmp_path)


@pytest.fixture(autouse=True)
async def utc_user(session: AsyncSession, user: User) -> None:
    user.timezone = "UTC"  # a printed time without a zone is the user's local time
    await session.commit()


async def recognise(
    sessionmaker: async_sessionmaker[AsyncSession],
    session: AsyncSession,
    storage: LocalStorage,
    user: User,
    result: ExtractedReceipt,
    sha: str = "a",
) -> Receipt:
    receipt = make_receipt(user, sha256=sha * 64)
    receipt.storage_key = await storage.save(b"x", ext="jpg")
    session.add(receipt)
    await session.commit()
    await ReceiptWorker(sessionmaker, storage, RecognitionPipeline([Fake(result)])).run_once()
    query = select(Receipt).where(Receipt.id == receipt.id).options(selectinload(Receipt.items))
    return (await session.scalars(query.execution_options(populate_existing=True))).one()


async def all_expenses(session: AsyncSession) -> list[Expense]:
    query = select(Expense).order_by(Expense.id).execution_options(populate_existing=True)
    return list(await session.scalars(query))


async def pay(
    sessionmaker: async_sessionmaker[AsyncSession],
    user: User,
    op_id: str = "p1",
    amount: int = -12550,
    at: int = PAID_TS,
) -> int:
    bank = FakeBank(BLACK)
    bank.items = {"black": [operation(op_id, amount, time=at)]}
    return await make_sync(sessionmaker, bank, user.telegram_id).sync_once()


async def test_receipt_after_the_payment_completes_the_payment(
    sessionmaker: async_sessionmaker[AsyncSession],
    session: AsyncSession,
    storage: LocalStorage,
    user: User,
) -> None:
    assert await pay(sessionmaker, user) == 1

    receipt = await recognise(sessionmaker, session, storage, user, SHOP)

    (expense,) = await all_expenses(session)
    assert receipt.status == ReceiptStatus.PARSED and len(receipt.items) == 1
    assert expense.receipt_id == receipt.id and expense.source == ExpenseSource.BANK
    assert (expense.amount, expense.currency, expense.merchant) == (
        Decimal("125.50"),
        "UAH",
        "Сільпо",
    )
    assert expense.spent_at == PAID  # the bank's time stays
    assert expense.amount_base == Decimal("125.50")


async def test_payment_after_the_receipt_completes_the_receipt(
    sessionmaker: async_sessionmaker[AsyncSession],
    session: AsyncSession,
    storage: LocalStorage,
    user: User,
) -> None:
    receipt = await recognise(sessionmaker, session, storage, user, SHOP)

    assert await pay(sessionmaker, user) == 0  # no new expense

    (expense,) = await all_expenses(session)
    assert expense.receipt_id == receipt.id and expense.source == ExpenseSource.RECEIPT
    assert expense.merchant == "Сільпо" and expense.spent_at == PAID
    link = await session.scalar(select(BankTransaction).execution_options(populate_existing=True))
    assert link is not None and link.expense_id == expense.id
    assert await pay(sessionmaker, user) == 0  # and it is not imported again
    assert len(await all_expenses(session)) == 1


async def test_two_possible_payments_are_not_merged(
    sessionmaker: async_sessionmaker[AsyncSession],
    session: AsyncSession,
    storage: LocalStorage,
    user: User,
) -> None:
    await pay(sessionmaker, user, "p1")
    await pay(sessionmaker, user, "p2", at=PAID_TS + 600)

    receipt = await recognise(sessionmaker, session, storage, user, SHOP)

    first, second, third = await all_expenses(session)
    assert (first.receipt_id, second.receipt_id) == (None, None)
    assert third.receipt_id == receipt.id and third.source == ExpenseSource.RECEIPT


async def test_two_possible_receipts_are_not_merged(
    sessionmaker: async_sessionmaker[AsyncSession],
    session: AsyncSession,
    storage: LocalStorage,
    user: User,
) -> None:
    other = SHOP.model_copy(update={"fiscal_number": "FN2"})
    await recognise(sessionmaker, session, storage, user, SHOP, "a")
    await recognise(sessionmaker, session, storage, user, other, "b")

    assert await pay(sessionmaker, user) == 1  # a third expense: nobody knows whose it is

    assert len(await all_expenses(session)) == 3


@pytest.mark.parametrize(
    ("paid_after", "amount"),
    [(timedelta(hours=3), -12550), (timedelta(minutes=0), -12551)],
    ids=["too far in time", "another amount"],
)
async def test_what_does_not_match_stays_apart(
    sessionmaker: async_sessionmaker[AsyncSession],
    session: AsyncSession,
    storage: LocalStorage,
    user: User,
    paid_after: timedelta,
    amount: int,
) -> None:
    await pay(sessionmaker, user, amount=amount, at=PAID_TS + int(paid_after.total_seconds()))

    await recognise(sessionmaker, session, storage, user, SHOP)

    assert [e.receipt_id is not None for e in await all_expenses(session)] == [False, True]


async def test_another_currency_or_user_never_matches(
    sessionmaker: async_sessionmaker[AsyncSession],
    session: AsyncSession,
    storage: LocalStorage,
    user: User,
    other_user: User,
) -> None:
    await pay(sessionmaker, user)
    in_euro = SHOP.model_copy(update={"currency": "EUR"})
    await recognise(sessionmaker, session, storage, other_user, SHOP, "a")
    await recognise(sessionmaker, session, storage, user, in_euro, "b")

    assert [e.receipt_id is not None for e in await all_expenses(session)] == [False, True, True]


async def test_a_receipt_without_a_time_is_not_matched(
    sessionmaker: async_sessionmaker[AsyncSession],
    session: AsyncSession,
    storage: LocalStorage,
    user: User,
) -> None:
    await pay(sessionmaker, user)
    undated = SHOP.model_copy(update={"purchased_at": None})

    await recognise(sessionmaker, session, storage, user, undated)

    assert [e.receipt_id is not None for e in await all_expenses(session)] == [False, True]


async def test_a_payment_does_not_complete_an_undated_receipt(
    sessionmaker: async_sessionmaker[AsyncSession],
    session: AsyncSession,
    storage: LocalStorage,
    user: User,
) -> None:
    undated = SHOP.model_copy(update={"purchased_at": None})
    await recognise(sessionmaker, session, storage, user, undated)

    assert await pay(sessionmaker, user) == 1


async def test_a_payment_already_completed_is_not_taken_twice(
    sessionmaker: async_sessionmaker[AsyncSession],
    session: AsyncSession,
    storage: LocalStorage,
    user: User,
) -> None:
    await pay(sessionmaker, user)
    await recognise(sessionmaker, session, storage, user, SHOP, "a")
    twin = SHOP.model_copy(update={"fiscal_number": "FN2"})

    await recognise(sessionmaker, session, storage, user, twin, "b")

    first, second = await all_expenses(session)
    assert first.source == ExpenseSource.BANK and second.source == ExpenseSource.RECEIPT


async def test_deleted_expenses_do_not_match(
    sessionmaker: async_sessionmaker[AsyncSession],
    session: AsyncSession,
    storage: LocalStorage,
    user: User,
) -> None:
    await pay(sessionmaker, user)
    (payment,) = await all_expenses(session)
    await ExpenseService(session).delete(user.id, payment.id)
    await session.commit()

    await recognise(sessionmaker, session, storage, user, SHOP)

    assert [e.receipt_id is not None for e in await all_expenses(session)] == [False, True]


async def test_deleting_the_receipt_keeps_the_card_payment(
    sessionmaker: async_sessionmaker[AsyncSession],
    session: AsyncSession,
    storage: LocalStorage,
    user: User,
) -> None:
    from app.core.config import Settings
    from app.services.receipts import ReceiptService

    await pay(sessionmaker, user)
    receipt = await recognise(sessionmaker, session, storage, user, SHOP)

    await ReceiptService(session, storage, Settings()).delete(user.id, receipt.id)

    (expense,) = await all_expenses(session)
    assert expense.deleted_at is None and expense.receipt_id is None
    assert expense.source == ExpenseSource.BANK and expense.merchant == "Сільпо"


async def test_the_window_is_inclusive_and_matcher_ignores_an_unknown_time(
    session: AsyncSession, user: User
) -> None:
    expense = await ExpenseService(session).create(
        user,
        amount=Decimal("10.00"),
        spent_at=PAID,
        source=ExpenseSource.BANK,
    )
    matcher = PurchaseMatcher(session)

    edge = await matcher.bank_expense_for_receipt(
        user.id, Decimal("10.00"), "UAH", PAID + MATCH_WINDOW
    )
    beyond = await matcher.bank_expense_for_receipt(
        user.id, Decimal("10.00"), "UAH", PAID + MATCH_WINDOW + timedelta(seconds=1)
    )
    unknown = await matcher.bank_expense_for_receipt(user.id, Decimal("10.00"), "UAH", None)

    assert edge is not None and edge.id == expense.id
    assert beyond is None and unknown is None


async def test_a_payment_with_a_category_keeps_it_when_the_receipt_completes_it(
    sessionmaker: async_sessionmaker[AsyncSession],
    session: AsyncSession,
    storage: LocalStorage,
    user: User,
) -> None:
    groceries = Category(name="Продукти")
    session.add(groceries)
    await session.commit()
    await pay(sessionmaker, user)  # mcc 5411: groceries

    await recognise(sessionmaker, session, storage, user, SHOP)

    (expense,) = await all_expenses(session)
    assert expense.category_id == groceries.id and expense.merchant == "Сільпо"


async def test_a_receipt_recognised_again_updates_the_same_expense(
    sessionmaker: async_sessionmaker[AsyncSession],
    session: AsyncSession,
    storage: LocalStorage,
    user: User,
) -> None:
    session.add(Category(name="Інше"))
    await session.commit()
    receipt = await recognise(sessionmaker, session, storage, user, SHOP)
    receipt.status = ReceiptStatus.PENDING
    await session.commit()
    undated = SHOP.model_copy(update={"purchased_at": None, "total": Decimal("99.00")})

    worker = ReceiptWorker(sessionmaker, storage, RecognitionPipeline([Fake(undated)]))
    await worker.run_once()

    (expense,) = await all_expenses(session)
    assert expense.receipt_id == receipt.id and expense.amount == Decimal("99.00")
    assert expense.spent_at == PAID + timedelta(minutes=4)  # the printed time is not lost

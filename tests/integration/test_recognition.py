from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from app.db.models import Category, Expense, Receipt, ReceiptStatus, User
from app.receipts.extractors.base import ExtractedItem, ExtractedReceipt
from app.receipts.pipeline import RecognitionPipeline
from app.receipts.storage import LocalStorage
from app.receipts.worker import ReceiptWorker
from app.repositories.rates import RateRepository
from app.services.expenses import ExpenseService
from tests.integration.test_models import make_receipt

LIDL = ExtractedReceipt(
    merchant="Lidl",
    purchased_at=datetime(2026, 12, 12, 12, 19),
    total=Decimal("6.35"),
    currency="EUR",
    items=[ExtractedItem(name="Kuracie prsia", quantity=Decimal("1.414"), total=Decimal("6.35"))],
    confidence=1.0,
)


class Fake:
    def __init__(self, name: str, result: ExtractedReceipt | None) -> None:
        self.name, self.result = name, result

    async def extract(self, file: bytes, mime_type: str) -> ExtractedReceipt | None:
        return self.result


@pytest.fixture
def storage(tmp_path: Path) -> LocalStorage:
    return LocalStorage(tmp_path)


@pytest.fixture
async def categories(session: AsyncSession) -> dict[str, int]:
    rows = [Category(name=name) for name in ("Продукти", "Подарунки", "Інше")]
    session.add_all(rows)
    await session.commit()
    return {row.name: row.id for row in rows}


async def recognise(
    sessionmaker: async_sessionmaker[AsyncSession],
    session: AsyncSession,
    storage: LocalStorage,
    user: User,
    sha: str,
    **results: ExtractedReceipt | None,
) -> Receipt:
    receipt = make_receipt(user, sha256=sha * 64)
    receipt.storage_key = await storage.save(b"file", ext="jpg")
    session.add(receipt)
    await session.commit()
    pipeline = RecognitionPipeline([Fake(name, result) for name, result in results.items()])
    await ReceiptWorker(sessionmaker, storage, pipeline).run_once()
    query = select(Receipt).where(Receipt.id == receipt.id).options(selectinload(Receipt.items))
    return (await session.scalars(query.execution_options(populate_existing=True))).one()


async def expense_of(session: AsyncSession, receipt: Receipt) -> Expense | None:
    query = select(Expense).where(Expense.receipt_id == receipt.id)
    return await session.scalar(query.execution_options(populate_existing=True))


async def test_receipt_becomes_an_expense_with_items(
    sessionmaker: async_sessionmaker[AsyncSession],
    session: AsyncSession,
    storage: LocalStorage,
    user: User,
    categories: dict[str, int],
) -> None:
    user.default_currency, user.timezone = "UAH", "Europe/Bratislava"
    await session.commit()

    receipt = await recognise(sessionmaker, session, storage, user, "a", ocr=LIDL)

    expense = await expense_of(session, receipt)
    assert expense is not None and receipt.status == ReceiptStatus.PARSED
    assert (expense.amount, expense.currency, expense.merchant) == (Decimal("6.35"), "EUR", "Lidl")
    assert expense.category_id == categories["Продукти"]
    assert expense.spent_at == datetime(2026, 12, 12, 11, 19, tzinfo=UTC)  # user's local time
    assert [(item.position, item.name) for item in receipt.items] == [(1, "Kuracie prsia")]
    assert receipt.parsed_total == Decimal("6.35") and receipt.raw_payload["confidence"] == 1.0


async def test_the_users_category_is_remembered(
    sessionmaker: async_sessionmaker[AsyncSession],
    session: AsyncSession,
    storage: LocalStorage,
    user: User,
    categories: dict[str, int],
) -> None:
    first = await recognise(sessionmaker, session, storage, user, "a", ocr=LIDL)
    expense = await expense_of(session, first)
    assert expense is not None
    await ExpenseService(session).update(
        user.id, expense.id, {"category_id": categories["Подарунки"]}
    )
    await session.commit()

    again = LIDL.model_copy(update={"merchant": "LIDL"})
    second = await recognise(sessionmaker, session, storage, user, "b", ocr=again)

    assert (await expense_of(session, second)).category_id == categories["Подарунки"]


async def test_second_picture_of_a_receipt_is_a_duplicate(
    sessionmaker: async_sessionmaker[AsyncSession],
    session: AsyncSession,
    storage: LocalStorage,
    user: User,
    categories: dict[str, int],
) -> None:
    qr = ExtractedReceipt(fiscal_number="O-1", currency="EUR", confidence=0.5)
    first = await recognise(sessionmaker, session, storage, user, "a", qr=qr, ocr=LIDL)
    second = await recognise(sessionmaker, session, storage, user, "b", qr=qr, ocr=LIDL)

    assert second.status == ReceiptStatus.DUPLICATE
    assert second.raw_payload["duplicate_of"] == first.id
    assert await session.scalar(select(func.count()).select_from(Expense)) == 1

    # Once the expense is deleted, the receipt may be added again
    (await expense_of(session, first)).deleted_at = func.now()
    await session.commit()
    third = await recognise(sessionmaker, session, storage, user, "c", qr=qr, ocr=LIDL)
    assert (third.status, third.fiscal_number) == (ReceiptStatus.PARSED, "O-1")


@pytest.mark.parametrize(
    ("results", "error"),
    [
        ({"qr": None, "ocr": None}, "not_a_receipt"),
        ({"qr": ExtractedReceipt(fiscal_number="O-2"), "ocr": None}, "total_not_found"),
    ],
)
async def test_nothing_to_record(
    sessionmaker: async_sessionmaker[AsyncSession],
    session: AsyncSession,
    storage: LocalStorage,
    user: User,
    results: dict[str, ExtractedReceipt | None],
    error: str,
) -> None:
    receipt = await recognise(sessionmaker, session, storage, user, "a", **results)

    assert (receipt.status, receipt.error_message) == (ReceiptStatus.FAILED, error)
    assert await expense_of(session, receipt) is None


async def test_unknown_currency_and_date_fall_back_to_the_user(
    sessionmaker: async_sessionmaker[AsyncSession],
    session: AsyncSession,
    storage: LocalStorage,
    user: User,
) -> None:
    bare = ExtractedReceipt(total=Decimal(5), confidence=0.5)

    receipt = await recognise(sessionmaker, session, storage, user, "a", ocr=bare)

    expense = await expense_of(session, receipt)
    assert expense is not None and expense.currency == user.default_currency
    assert expense.spent_at is not None and receipt.parsed_currency is None


async def test_recognised_expense_is_converted_to_the_base_currency(
    sessionmaker: async_sessionmaker[AsyncSession],
    session: AsyncSession,
    storage: LocalStorage,
    user: User,
    categories: dict[str, int],
) -> None:
    user.timezone = "Europe/Bratislava"
    await RateRepository(session).save(date(2026, 12, 12), {"EUR": Decimal("48.00")})
    await session.commit()

    receipt = await recognise(sessionmaker, session, storage, user, "a", ocr=LIDL)

    expense = await expense_of(session, receipt)
    assert expense is not None and (expense.amount, expense.currency) == (Decimal("6.35"), "EUR")
    assert expense.amount_base == Decimal("304.80")  # 6.35 EUR to UAH on the day of the receipt

"""Rare paths found by the coverage report: each test names the situation."""

import asyncio
from decimal import Decimal
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import Category, Expense, Receipt, ReceiptStatus, User
from app.monobank.client import MonobankAuthError
from app.receipts.errors import RecognitionError, TransientError
from app.receipts.storage import LocalStorage
from app.receipts.worker import ReceiptWorker
from app.repositories.users import UserRepository
from app.services.categorizer import Categorizer
from app.services.receipts import ReceiptService
from tests.integration.test_monobank_sync import BLACK, FakeBank, make_sync, operation
from tests.integration.test_receipt_worker import Notifications, add_receipt, parse
from tests.integration.test_service_edges import service, storage, upload  # noqa: F401

# --- API: nulls that must not clear required fields, and the receipt status filter


async def test_a_category_name_cannot_be_cleared(
    client: AsyncClient, session: AsyncSession, user: User, auth_headers: dict[str, str]
) -> None:
    category = Category(user_id=user.id, name="Кава")
    session.add(category)
    await session.flush()

    response = await client.patch(
        f"/api/v1/categories/{category.id}", json={"name": None}, headers=auth_headers
    )

    assert response.status_code == 422


@pytest.mark.parametrize("field", ["amount", "currency", "spent_at"])
async def test_required_expense_fields_cannot_be_cleared(
    client: AsyncClient, session: AsyncSession, user: User, auth_headers: dict[str, str], field: str
) -> None:
    created = await client.post("/api/v1/expenses", json={"amount": "5"}, headers=auth_headers)

    response = await client.patch(
        f"/api/v1/expenses/{created.json()['id']}", json={field: None}, headers=auth_headers
    )

    assert response.status_code == 422


async def test_receipts_can_be_listed_by_status(
    client: AsyncClient,
    session: AsyncSession,
    service: ReceiptService,  # noqa: F811
    user: User,
    auth_headers: dict[str, str],
) -> None:
    await upload(service, user)

    pending = await client.get("/api/v1/receipts?status=pending", headers=auth_headers)
    failed = await client.get("/api/v1/receipts?status=failed", headers=auth_headers)

    everything = await client.get("/api/v1/receipts", headers=auth_headers)

    assert [item["status"] for item in pending.json()["items"]] == ["pending"]
    assert failed.json()["items"] == []
    assert everything.json()["total"] == 1


# --- repositories and services


async def test_the_base_repository_lists_rows_in_order(
    session: AsyncSession, user: User, other_user: User
) -> None:
    rows = await UserRepository(session).list(limit=1, offset=1)

    assert [row.id for row in rows] == [other_user.id]


async def test_nothing_is_remembered_without_a_merchant(session: AsyncSession, user: User) -> None:
    await Categorizer(session).remember(user.id, None, 1)
    await Categorizer(session).remember(user.id, "", 1)


async def test_a_manual_expense_without_a_note_falls_back_to_the_default_category(
    session: AsyncSession, user: User
) -> None:
    other = Category(name="Інше")
    session.add(other)
    await session.flush()

    assert await Categorizer(session).choose_for_note(user.id, None) == other.id
    assert await Categorizer(session).choose_for_note(user.id, "") == other.id


async def test_a_category_named_in_the_note_is_chosen(session: AsyncSession, user: User) -> None:
    coffee = Category(name="Кава")
    session.add(coffee)
    await session.flush()

    assert await Categorizer(session).choose_for_note(user.id, "ранкова кава з собою") == coffee.id


async def test_a_duplicate_insert_that_cannot_be_explained_is_raised(
    service: ReceiptService,  # noqa: F811
    user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def add(receipt: Receipt) -> Receipt:
        raise IntegrityError("insert", {}, Exception("something else"))

    monkeypatch.setattr(service.receipts, "add", add)

    with pytest.raises(IntegrityError):
        await upload(service, user)


async def test_deleting_a_receipt_that_has_no_expense(
    session: AsyncSession,
    service: ReceiptService,  # noqa: F811
    user: User,
) -> None:
    receipt_id = await upload(service, user)

    key = await service.delete(user.id, receipt_id)

    assert key and await exists(session, receipt_id) is False


async def test_manual_entry_keeps_the_category_the_user_already_chose(
    session: AsyncSession,
    service: ReceiptService,  # noqa: F811
    user: User,
) -> None:
    session.add_all([Category(name="Інше"), Category(name="Їжа")])
    await session.flush()
    receipt = await service.get(user.id, await upload(service, user))
    receipt.status = ReceiptStatus.FAILED
    first = await service.enter_manually(user, receipt.id, Decimal(10))
    expense_id = await service.expense_id(first)
    assert expense_id is not None
    expense = await session.get_one(Expense, expense_id, populate_existing=True)
    food = await session.scalar(select(Category).where(Category.name == "Їжа"))
    assert food is not None
    expense.category_id = food.id

    await service.enter_manually(user, receipt.id, Decimal(20))

    assert expense.category_id == food.id


# --- monobank


async def test_a_rejected_token_while_reading_an_account_stops_the_sync(
    sessionmaker: async_sessionmaker[AsyncSession], user: User
) -> None:
    bank = FakeBank(BLACK)

    async def refuse(*args: Any) -> list[Any]:
        raise MonobankAuthError("no")

    bank.statement = refuse  # type: ignore[method-assign]

    with pytest.raises(MonobankAuthError):
        await make_sync(sessionmaker, bank, user.telegram_id).sync_once()


async def test_an_account_in_an_unknown_currency_is_skipped(
    sessionmaker: async_sessionmaker[AsyncSession], session: AsyncSession, user: User
) -> None:
    from app.monobank.client import Account

    odd = Account(id="odd", currency_code=999, iban="UA9")
    bank = FakeBank(odd, BLACK)
    bank.items = {"odd": [operation("x")], "black": [operation("y")]}

    created = await make_sync(sessionmaker, bank, user.telegram_id).sync_once()

    assert created == 1  # only the hryvnia account


async def test_the_settled_amount_of_an_operation_that_is_not_an_expense(
    sessionmaker: async_sessionmaker[AsyncSession], session: AsyncSession, user: User
) -> None:
    bank = FakeBank(BLACK)
    cash = operation("atm", -50000, mcc=6011)  # cash is not spending: no expense behind it
    bank.items = {"black": [cash]}
    sync = make_sync(sessionmaker, bank, user.telegram_id)
    await sync.sync_once()
    bank.items = {"black": [operation("atm", -50100, mcc=6011)]}

    assert await sync.sync_once() == 0  # the amount is noted, nothing breaks


# --- the receipt worker


async def exists(session: AsyncSession, receipt_id: int) -> bool:
    query = select(Receipt.id).where(Receipt.id == receipt_id)
    return await session.scalar(query) is not None


@pytest.fixture
def idle_worker(
    sessionmaker: async_sessionmaker[AsyncSession],
    storage: LocalStorage,  # noqa: F811
) -> ReceiptWorker:
    return ReceiptWorker(sessionmaker, storage, parse, notifier=Notifications())


async def test_an_idle_worker_waits_and_stops_promptly(
    idle_worker: ReceiptWorker, monkeypatch: pytest.MonkeyPatch
) -> None:
    looked: list[str] = []

    async def nothing_to_do() -> bool:
        looked.append("queue")
        return False

    async def nothing_stale() -> None:
        looked.append("stale")

    # The database is not the point here: the loop must wait for a signal, not spin
    monkeypatch.setattr(idle_worker, "run_once", nothing_to_do)
    monkeypatch.setattr(idle_worker, "recover_stale", nothing_stale)

    idle_worker.start()
    await asyncio.sleep(0.1)
    assert looked == ["queue", "stale"] * idle_worker.concurrency

    await asyncio.wait_for(idle_worker.stop(), timeout=2)


@pytest.mark.parametrize("error", [RecognitionError("not_a_receipt"), TransientError("later")])
async def test_a_receipt_deleted_while_it_was_processed_is_forgotten(
    sessionmaker: async_sessionmaker[AsyncSession],
    session: AsyncSession,
    storage: LocalStorage,  # noqa: F811
    user: User,
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
) -> None:
    receipt = await add_receipt(session, storage, user)
    notifications = Notifications()
    worker = ReceiptWorker(sessionmaker, storage, parse, notifier=notifications)

    async def vanish(receipt_id: int) -> None:
        async with sessionmaker.begin() as other:
            await other.delete(await other.get_one(Receipt, receipt_id))
        raise error

    monkeypatch.setattr(worker, "_process", vanish)

    assert await worker.run_once()
    assert await exists(session, receipt.id) is False


async def test_a_receipt_deleted_before_processing_starts(
    sessionmaker: async_sessionmaker[AsyncSession],
    session: AsyncSession,
    storage: LocalStorage,  # noqa: F811
    user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    receipt = await add_receipt(session, storage, user)
    worker = ReceiptWorker(sessionmaker, storage, parse)
    original = worker._process

    async def after_delete(receipt_id: int) -> None:
        async with sessionmaker.begin() as other:
            await other.delete(await other.get_one(Receipt, receipt_id))
        await original(receipt_id)

    monkeypatch.setattr(worker, "_process", after_delete)

    assert await worker.run_once()
    assert await exists(session, receipt.id) is False


async def test_a_notifier_that_fails_does_not_undo_the_result(
    sessionmaker: async_sessionmaker[AsyncSession],
    session: AsyncSession,
    storage: LocalStorage,  # noqa: F811
    user: User,
) -> None:
    class Broken:
        async def notify(self, receipt_id: int) -> None:
            raise RuntimeError("telegram is down")

    receipt = await add_receipt(session, storage, user)
    worker = ReceiptWorker(sessionmaker, storage, parse, notifier=Broken())

    assert await worker.run_once()

    await session.refresh(receipt)
    assert receipt.status == ReceiptStatus.PARSED

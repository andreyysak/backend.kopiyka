import asyncio
import os
from collections import Counter
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import delete, func, pool, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.models import Receipt, ReceiptStatus, User
from app.receipts.errors import RecognitionError, TransientError
from app.receipts.pipeline import RecognitionPipeline
from app.receipts.storage import LocalStorage
from app.receipts.worker import Processor, ReceiptWorker
from tests.integration.test_models import make_receipt


@pytest.fixture
def storage(tmp_path: Path) -> LocalStorage:
    return LocalStorage(tmp_path)


class Notifications(list[int]):
    async def notify(self, receipt_id: int) -> None:
        self.append(receipt_id)


async def parse(session: AsyncSession, receipt: Receipt, data: bytes) -> None:
    receipt.status = ReceiptStatus.PARSED


def raising(error: BaseException) -> Processor:
    async def processor(session: AsyncSession, receipt: Receipt, data: bytes) -> None:
        receipt.parsed_merchant = "half done"
        await session.flush()
        raise error

    return processor


async def add_receipt(
    session: AsyncSession, storage: LocalStorage, user: User, sha256: str = "a" * 64
) -> Receipt:
    receipt = make_receipt(user, sha256=sha256)
    receipt.storage_key = await storage.save(b"file", ext="jpg")
    session.add(receipt)
    await session.commit()
    return receipt


@pytest.mark.parametrize(
    ("processor", "status", "error"),
    [
        (parse, ReceiptStatus.PARSED, None),
        (RecognitionPipeline([]), ReceiptStatus.FAILED, "not_a_receipt"),
        (raising(RecognitionError("not_a_receipt")), ReceiptStatus.FAILED, "not_a_receipt"),
        (raising(KeyError("bug")), ReceiptStatus.FAILED, "internal_error"),
    ],
)
async def test_outcomes_are_saved_and_announced(
    sessionmaker: async_sessionmaker[AsyncSession],
    session: AsyncSession,
    storage: LocalStorage,
    user: User,
    processor: Processor,
    status: ReceiptStatus,
    error: str | None,
) -> None:
    receipt = await add_receipt(session, storage, user)
    notifications = Notifications()
    worker = ReceiptWorker(sessionmaker, storage, processor, notifier=notifications)

    assert await worker.run_once()
    assert not await worker.run_once()

    await session.refresh(receipt)
    assert (receipt.status, receipt.error_message, receipt.attempts) == (status, error, 1)
    assert receipt.processed_at is not None
    assert receipt.parsed_merchant is None  # a failed step leaves nothing half written
    assert notifications == [receipt.id]


async def test_missing_file_fails_the_receipt(
    sessionmaker: async_sessionmaker[AsyncSession],
    session: AsyncSession,
    storage: LocalStorage,
    user: User,
) -> None:
    receipt = await add_receipt(session, storage, user)
    await storage.delete(receipt.storage_key)

    await ReceiptWorker(sessionmaker, storage, parse).run_once()

    await session.refresh(receipt)
    assert receipt.status == ReceiptStatus.FAILED


async def test_temporary_errors_are_retried_three_times(
    sessionmaker: async_sessionmaker[AsyncSession],
    session: AsyncSession,
    storage: LocalStorage,
    user: User,
) -> None:
    receipt = await add_receipt(session, storage, user)
    notifications = Notifications()
    worker = ReceiptWorker(sessionmaker, storage, raising(TransientError()), notifier=notifications)

    for attempt in (1, 2):
        assert await worker.run_once()
        await session.refresh(receipt)
        assert (receipt.status, receipt.attempts) == (ReceiptStatus.PENDING, attempt)
        assert not await worker.run_once()  # waits out the backoff
        await session.execute(update(Receipt).values(next_attempt_at=None))
        await session.commit()
    assert notifications == []

    await worker.run_once()

    await session.refresh(receipt)
    assert (receipt.status, receipt.error_message) == (ReceiptStatus.FAILED, "temporary_error")
    assert notifications == [receipt.id]


@pytest.mark.parametrize(
    ("minutes", "attempts", "status"),
    [
        (6, 1, ReceiptStatus.PENDING),
        (6, 3, ReceiptStatus.FAILED),
        (1, 1, ReceiptStatus.PROCESSING),
    ],
)
async def test_stale_receipts_are_recovered(
    sessionmaker: async_sessionmaker[AsyncSession],
    session: AsyncSession,
    storage: LocalStorage,
    user: User,
    minutes: int,
    attempts: int,
    status: ReceiptStatus,
) -> None:
    receipt = await add_receipt(session, storage, user)
    await session.execute(
        update(Receipt).values(
            status=ReceiptStatus.PROCESSING,
            attempts=attempts,
            updated_at=func.now() - timedelta(minutes=minutes),
        )
    )
    await session.commit()

    await ReceiptWorker(sessionmaker, storage, parse).recover_stale()

    await session.refresh(receipt)
    assert receipt.status == status


async def test_shutdown_returns_an_unfinished_receipt_to_the_queue(
    sessionmaker: async_sessionmaker[AsyncSession],
    session: AsyncSession,
    storage: LocalStorage,
    user: User,
) -> None:
    receipt = await add_receipt(session, storage, user)
    started = asyncio.Event()

    async def hang(session: AsyncSession, receipt: Receipt, data: bytes) -> None:
        started.set()
        await asyncio.sleep(60)

    worker = ReceiptWorker(sessionmaker, storage, hang, concurrency=1)
    worker.start()
    await started.wait()

    await worker.stop(grace=0.01)

    await session.refresh(receipt)
    assert (receipt.status, receipt.attempts) == (ReceiptStatus.PENDING, 0)


async def test_concurrent_workers_process_each_receipt_once(
    schema: None, storage: LocalStorage
) -> None:
    # Real separate connections and commits: row locks are what is being tested
    engine = create_async_engine(os.environ["DATABASE_URL"], poolclass=pool.NullPool)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with sessions.begin() as session:
        user = User(telegram_id=987_654_321)
        session.add(user)
        await session.flush()
        for number in range(8):
            receipt = make_receipt(user, sha256=str(number) * 64)
            receipt.storage_key = await storage.save(b"file", ext="jpg")
            session.add(receipt)
    processed: Counter[int] = Counter()
    finished = asyncio.Event()

    async def count(session: AsyncSession, receipt: Receipt, data: bytes) -> None:
        processed[receipt.id] += 1
        await asyncio.sleep(0.01)
        receipt.status = ReceiptStatus.PARSED
        if sum(processed.values()) == 8:
            finished.set()

    workers = [ReceiptWorker(sessions, storage, count, concurrency=2) for _ in range(2)]
    try:
        for worker in workers:
            worker.start()
        async with asyncio.timeout(10):
            await finished.wait()
        for worker in workers:
            await worker.stop()

        assert len(processed) == 8 and set(processed.values()) == {1}
        async with sessions() as session:
            statuses = await session.scalars(
                select(Receipt.status).where(Receipt.user_id == user.id)
            )
            assert set(statuses) == {ReceiptStatus.PARSED}
    finally:
        for worker in workers:
            await worker.stop()
        async with sessions.begin() as session:
            await session.execute(delete(User).where(User.id == user.id))
        await engine.dispose()

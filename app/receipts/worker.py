"""Background recognition. The `receipts` table is the queue: no Redis, no Celery."""

import asyncio
import contextlib
from collections.abc import Awaitable, Callable
from datetime import timedelta

import structlog
from sqlalchemy import func
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import Receipt, ReceiptStatus
from app.receipts.errors import RecognitionError, TransientError
from app.receipts.notifier import ReceiptNotifier
from app.receipts.storage import Storage
from app.repositories.receipts import ReceiptRepository

logger = structlog.get_logger(__name__)

# Fills the receipt and sets its final status, inside the given transaction
Processor = Callable[[AsyncSession, Receipt, bytes], Awaitable[None]]

MAX_ATTEMPTS = 3
RETRY_DELAY = timedelta(seconds=30)  # doubles with every attempt
PROCESS_TIMEOUT = 240.0  # must stay below STALE_AFTER
STALE_AFTER = timedelta(minutes=5)
IDLE_WAIT = 10.0
SHUTDOWN_GRACE = 30.0


class ReceiptWorker:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        storage: Storage,
        processor: Processor,
        *,
        concurrency: int = 2,
        notifier: ReceiptNotifier | None = None,
    ) -> None:
        self.sessionmaker = sessionmaker
        self.storage = storage
        self.processor = processor
        self.concurrency = concurrency
        self.notifier = notifier
        self.wake = asyncio.Event()  # set when a new receipt is committed
        self._stopping = asyncio.Event()
        self._tasks: list[asyncio.Task[None]] = []

    def start(self) -> None:
        self._stopping.clear()
        self._tasks = [asyncio.create_task(self._loop()) for _ in range(self.concurrency)]

    async def stop(self, grace: float = SHUTDOWN_GRACE) -> None:
        """Let current receipts finish; after `grace` seconds put them back in the queue."""
        self._stopping.set()
        self.wake.set()
        if not self._tasks:
            return
        _, unfinished = await asyncio.wait(self._tasks, timeout=grace)
        for task in unfinished:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks = []

    async def _loop(self) -> None:
        while not self._stopping.is_set():
            # Cleared before looking: a receipt committed meanwhile sets it again
            self.wake.clear()
            try:
                if await self.run_once():
                    continue
                await self.recover_stale()
            except Exception:  # e.g. the database is down; the loop must survive
                logger.exception("receipt_worker_error")
            if not self._stopping.is_set():
                with contextlib.suppress(TimeoutError):
                    async with asyncio.timeout(IDLE_WAIT):
                        await self.wake.wait()

    async def recover_stale(self) -> None:
        async with self.sessionmaker.begin() as session:
            count = await ReceiptRepository(session).reset_stale(
                older_than=STALE_AFTER, max_attempts=MAX_ATTEMPTS
            )
        if count:
            logger.warning("receipts_recovered", count=count)

    async def run_once(self) -> bool:
        """Process one pending receipt. False if there was nothing to do."""
        async with self.sessionmaker.begin() as session:
            claimed = await ReceiptRepository(session).claim_next_pending()
        if claimed is None:
            return False
        receipt_id, attempts = claimed.id, claimed.attempts
        try:
            await self._process(receipt_id)
        except asyncio.CancelledError:  # shutting down: not the receipt's fault
            await self._requeue(receipt_id, attempts - 1, delay=None)
            raise
        except RecognitionError as exc:
            await self._fail(receipt_id, exc.code)
        except (TransientError, TimeoutError, ConnectionError, OperationalError):
            logger.warning("receipt_temporary_failure", receipt_id=receipt_id, exc_info=True)
            if attempts < MAX_ATTEMPTS:
                delay = RETRY_DELAY * 2 ** (attempts - 1)
                await self._requeue(receipt_id, attempts, delay=delay)
                return True  # not final yet: nothing to tell the user
            await self._fail(receipt_id, "temporary_error")
        except Exception:
            logger.exception("receipt_processing_failed", receipt_id=receipt_id)
            await self._fail(receipt_id, "internal_error")
        await self._notify(receipt_id)
        return True

    async def _process(self, receipt_id: int) -> None:
        async with self.sessionmaker.begin() as session:
            receipt = await ReceiptRepository(session).get(receipt_id)
            if receipt is None:  # deleted by the user meanwhile
                return
            async with asyncio.timeout(PROCESS_TIMEOUT):
                data = await self.storage.open(receipt.storage_key)
                await self.processor(session, receipt, data)
            receipt.processed_at = func.now()
            receipt.error_message = None
            receipt.next_attempt_at = None

    async def _fail(self, receipt_id: int, code: str) -> None:
        async with self.sessionmaker.begin() as session:
            if receipt := await ReceiptRepository(session).get(receipt_id):
                receipt.status = ReceiptStatus.FAILED
                receipt.error_message = code
                receipt.processed_at = func.now()

    async def _requeue(self, receipt_id: int, attempts: int, *, delay: timedelta | None) -> None:
        async with self.sessionmaker.begin() as session:
            if receipt := await ReceiptRepository(session).get(receipt_id):
                receipt.status = ReceiptStatus.PENDING
                receipt.attempts = attempts
                receipt.next_attempt_at = func.now() + delay if delay else None

    async def _notify(self, receipt_id: int) -> None:
        if self.notifier is None:
            return
        try:
            await self.notifier.notify(receipt_id)
        except Exception:  # the result is saved; a lost message must not undo it
            logger.exception("receipt_notification_failed", receipt_id=receipt_id)

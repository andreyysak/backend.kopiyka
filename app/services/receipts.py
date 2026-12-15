import asyncio
import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, time
from decimal import Decimal
from pathlib import PurePath
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import event
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    TooManyRequestsError,
    ValidationError,
)
from app.db.models import (
    Expense,
    ExpenseSource,
    Receipt,
    ReceiptExtractorName,
    ReceiptSource,
    ReceiptStatus,
    User,
)
from app.receipts.files import prepare
from app.receipts.storage import Storage
from app.repositories.receipts import ReceiptRepository
from app.services.categorizer import Categorizer
from app.services.currency import CurrencyService
from app.services.expenses import ExpenseService


@dataclass(frozen=True, slots=True)
class TelegramMeta:
    """Where the file came from, to answer in the same chat later."""

    file_id: str
    file_unique_id: str
    chat_id: int
    message_id: int


@dataclass(frozen=True, slots=True)
class IngestResult:
    receipt: Receipt
    # The same file was uploaded before: `receipt` is that earlier one, left untouched
    is_duplicate: bool


class ReceiptService:
    def __init__(
        self,
        session: AsyncSession,
        storage: Storage,
        settings: Settings,
        queued: asyncio.Event | None = None,
    ) -> None:
        self.session = session
        self.receipts = ReceiptRepository(session)
        self.storage = storage
        self.max_bytes = settings.max_upload_mb * 1024 * 1024
        self.max_mb = settings.max_upload_mb
        self.daily_limit = settings.receipts_daily_limit
        self.queued = queued  # wakes the worker

    async def ingest(
        self,
        user: User,
        data: bytes,
        *,
        filename: str | None,
        source: ReceiptSource,
        tg_meta: TelegramMeta | None = None,
    ) -> IngestResult:
        """The only way a receipt file enters the system, for both the bot and the API."""
        if len(data) > self.max_bytes:
            raise ValidationError(f"Файл більший за {self.max_mb} МБ", code="file_too_large")
        sha256 = hashlib.sha256(data).hexdigest()  # of the file as the user sent it
        if existing := await self.receipts.get_by_sha256(user.id, sha256):
            return IngestResult(existing, is_duplicate=True)
        await self._check_daily_limit(user)

        file = await asyncio.to_thread(prepare, data)
        key = await self.storage.save(file.data, ext=file.extension)
        receipt = Receipt(
            user_id=user.id,
            source=source,
            storage_key=key,
            original_filename=PurePath(filename).name[:255] if filename else None,
            mime_type=file.mime_type,
            size_bytes=len(file.data),
            sha256=sha256,
            tg_file_id=tg_meta.file_id if tg_meta else None,
            tg_file_unique_id=tg_meta.file_unique_id if tg_meta else None,
            tg_chat_id=tg_meta.chat_id if tg_meta else None,
            tg_message_id=tg_meta.message_id if tg_meta else None,
        )
        try:
            async with self.session.begin_nested():
                await self.receipts.add(receipt)
        except IntegrityError:  # the same file arrived twice at once
            await self.storage.delete(key)
            if existing := await self.receipts.get_by_sha256(user.id, sha256):
                return IngestResult(existing, is_duplicate=True)
            raise
        self._wake_worker_after_commit()
        return IngestResult(receipt, is_duplicate=False)

    async def _check_daily_limit(self, user: User) -> None:
        """Recognition is expensive: so many new receipts a day, as the user sees the day."""
        zone = ZoneInfo(user.timezone)
        midnight = datetime.combine(datetime.now(zone).date(), time.min, zone)
        if await self.receipts.count_since(user.id, midnight) >= self.daily_limit:
            raise TooManyRequestsError(
                f"Денний ліміт чеків вичерпано: {self.daily_limit}. Спробуй завтра.",
                code="daily_receipt_limit",
            )

    async def get(self, user_id: int, receipt_id: int) -> Receipt:
        """With items. Someone else's receipt does not exist for this user."""
        receipt = await self.receipts.get_for_user(receipt_id, user_id)
        if receipt is None:
            raise NotFoundError("Чек не знайдено", code="receipt_not_found")
        return receipt

    async def search(
        self, user_id: int, *, status: ReceiptStatus | None, page: int, size: int
    ) -> tuple[Sequence[Receipt], int]:
        return await self.receipts.search(user_id, status=status, page=page, size=size)

    async def expense_id(self, receipt: Receipt) -> int | None:
        return (await self.receipts.expense_ids([receipt.id])).get(receipt.id)

    async def confirm(
        self, user_id: int, receipt_id: int, changes: Mapping[str, Any] | None = None
    ) -> Receipt:
        """The user agrees with the result, possibly after correcting the expense."""
        receipt = await self.get(user_id, receipt_id)
        expense_id = await self.expense_id(receipt)
        confirmable = (ReceiptStatus.PARSED, ReceiptStatus.CONFIRMED)
        if expense_id is None or receipt.status not in confirmable:
            raise ConflictError("Цей чек нема чого підтверджувати", code="receipt_not_parsed")
        if changes:
            await ExpenseService(self.session).update(user_id, expense_id, changes)
        receipt.status = ReceiptStatus.CONFIRMED
        await self.session.flush()
        return await self.get(user_id, receipt_id)

    async def reprocess(self, user_id: int, receipt_id: int) -> Receipt:
        """Recognise the stored file again."""
        receipt = await self.get(user_id, receipt_id)
        busy = (ReceiptStatus.PENDING, ReceiptStatus.PROCESSING, ReceiptStatus.CONFIRMED)
        if receipt.status in busy:
            raise ConflictError(
                "Цей чек зараз не можна обробити повторно", code="receipt_not_reprocessable"
            )
        await self.requeue(receipt)
        return await self.get(user_id, receipt_id)

    async def requeue(self, receipt: Receipt, tg_meta: TelegramMeta | None = None) -> None:
        """Back to the worker; with `tg_meta`, the result goes to that newer message."""
        receipt.status = ReceiptStatus.PENDING
        receipt.attempts = 0
        receipt.error_message = None
        receipt.next_attempt_at = None
        if tg_meta:
            receipt.tg_chat_id = tg_meta.chat_id
            receipt.tg_message_id = tg_meta.message_id
            receipt.tg_reply_message_id = None
        await self.session.flush()
        self._wake_worker_after_commit()

    async def enter_manually(
        self, user: User, receipt_id: int, amount: Decimal, currency: str | None = None
    ) -> Receipt:
        """The user types the amount of a receipt that could not be recognised."""
        receipt = await self.get(user.id, receipt_id)
        if receipt.status in (ReceiptStatus.PENDING, ReceiptStatus.PROCESSING):
            raise ConflictError("Чек ще обробляється", code="receipt_processing")
        expense = await self.receipts.expense_of(receipt.id)
        if expense is None:
            expense = Expense(user_id=user.id, receipt_id=receipt.id, source=ExpenseSource.RECEIPT)
            self.session.add(expense)
        expense.deleted_at = None
        expense.amount = amount
        expense.currency = currency or user.default_currency
        if expense.category_id is None:
            expense.category_id = await Categorizer(self.session).choose(user.id, expense.merchant)
        await CurrencyService(self.session).apply(expense, user)
        receipt.status = ReceiptStatus.CONFIRMED
        receipt.extractor = ReceiptExtractorName.MANUAL
        receipt.error_message = None
        await self.session.flush()
        return await self.get(user.id, receipt_id)

    async def delete(self, user_id: int, receipt_id: int) -> str:
        """Remove the receipt and its expense.

        Returns the storage key: delete the file only after the transaction is committed.
        """
        receipt = await self.get(user_id, receipt_id)
        if receipt.status == ReceiptStatus.PROCESSING:
            raise ConflictError("Чек ще обробляється", code="receipt_processing")
        if expense_id := await self.expense_id(receipt):
            expenses = ExpenseService(self.session)
            # A card payment completed by this receipt is still a payment: only the receipt goes
            if (await expenses.get(user_id, expense_id)).source is not ExpenseSource.BANK:
                await expenses.delete(user_id, expense_id)
        storage_key = receipt.storage_key
        await self.receipts.delete(receipt)
        return storage_key

    def _wake_worker_after_commit(self) -> None:
        # Earlier would be useless: the worker cannot see an uncommitted row
        if queued := self.queued:
            event.listen(
                self.session.sync_session, "after_commit", lambda _: queued.set(), once=True
            )

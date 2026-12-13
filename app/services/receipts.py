import asyncio
import hashlib
from dataclasses import dataclass
from pathlib import PurePath

from sqlalchemy import event
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import ValidationError
from app.db.models import Receipt, ReceiptSource, User
from app.receipts.files import prepare
from app.receipts.storage import Storage
from app.repositories.receipts import ReceiptRepository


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

    def _wake_worker_after_commit(self) -> None:
        # Earlier would be useless: the worker cannot see an uncommitted row
        if queued := self.queued:
            event.listen(
                self.session.sync_session, "after_commit", lambda _: queued.set(), once=True
            )

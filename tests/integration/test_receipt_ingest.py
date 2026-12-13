import asyncio
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import ValidationError
from app.db.models import ReceiptSource, ReceiptStatus, User
from app.receipts.storage import LocalStorage
from app.services.receipts import ReceiptService, TelegramMeta
from tests.images import image_bytes


@pytest.fixture
def storage(tmp_path: Path) -> LocalStorage:
    return LocalStorage(tmp_path)


def stored_files(storage: LocalStorage) -> list[Path]:
    return [path for path in storage.root.rglob("*") if path.is_file()]


async def test_ingest_queues_the_receipt(
    session: AsyncSession, storage: LocalStorage, settings: Settings, user: User
) -> None:
    queued = asyncio.Event()
    service = ReceiptService(session, storage, settings, queued)
    data = image_bytes()

    result = await service.ingest(
        user,
        data,
        filename="../../photo.pdf",  # the name does not decide the type
        source=ReceiptSource.TELEGRAM,
        tg_meta=TelegramMeta("file", "unique", chat_id=1, message_id=2),
    )

    receipt = result.receipt
    assert not result.is_duplicate
    assert (receipt.status, receipt.mime_type) == (ReceiptStatus.PENDING, "image/jpeg")
    assert (receipt.original_filename, receipt.tg_chat_id) == ("photo.pdf", 1)
    assert await storage.open(receipt.storage_key) == data
    assert not queued.is_set()  # not visible to the worker yet
    await session.commit()
    assert queued.is_set()


async def test_same_file_is_a_duplicate_per_user(
    session: AsyncSession,
    storage: LocalStorage,
    settings: Settings,
    user: User,
    other_user: User,
) -> None:
    service = ReceiptService(session, storage, settings)

    async def upload(owner: User) -> tuple[int, bool]:
        result = await service.ingest(owner, image_bytes(), filename=None, source=ReceiptSource.WEB)
        return result.receipt.id, result.is_duplicate

    first, again, someone_else = await upload(user), await upload(user), await upload(other_user)

    assert again == (first[0], True)
    assert someone_else[0] != first[0] and not someone_else[1]
    assert len(stored_files(storage)) == 2


@pytest.mark.parametrize(
    ("data", "code"),
    [
        (bytes(1024 * 1024 + 1), "file_too_large"),
        (b"#!/bin/sh\necho not a photo", "unsupported_file_type"),
    ],
)
async def test_rejected_files_leave_nothing(
    session: AsyncSession, storage: LocalStorage, user: User, data: bytes, code: str
) -> None:
    service = ReceiptService(session, storage, Settings(max_upload_mb=1))

    with pytest.raises(ValidationError) as error:
        await service.ingest(user, data, filename="receipt.jpg", source=ReceiptSource.WEB)

    assert error.value.code == code
    assert stored_files(storage) == []

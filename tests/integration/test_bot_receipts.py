import asyncio
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import Receipt, ReceiptStatus
from app.receipts.extractors.base import ExtractedReceipt
from app.receipts.pipeline import RecognitionPipeline
from app.receipts.storage import LocalStorage
from app.receipts.worker import ReceiptWorker
from tests.images import image_bytes
from tests.integration.bot import BotClient

LIDL = ExtractedReceipt(merchant="Lidl", total=Decimal("6.35"), currency="EUR", confidence=1.0)


class Fake:
    name = "ocr"

    def __init__(self, result: ExtractedReceipt | None) -> None:
        self.result = result

    async def extract(self, file: bytes, mime_type: str) -> ExtractedReceipt | None:
        return self.result


@pytest.fixture
def bot(sessionmaker: async_sessionmaker[AsyncSession], tmp_path: Path) -> BotClient:
    return BotClient(sessionmaker, storage_dir=tmp_path, max_upload_mb=1)


@pytest.fixture
def process(sessionmaker: async_sessionmaker[AsyncSession], tmp_path: Path):
    async def run(result: ExtractedReceipt | None = LIDL) -> None:
        worker = ReceiptWorker(
            sessionmaker, LocalStorage(tmp_path), RecognitionPipeline([Fake(result)])
        )
        while await worker.run_once():
            pass

    return run


async def receipts(session: AsyncSession) -> list[Receipt]:
    query = select(Receipt).order_by(Receipt.id).execution_options(populate_existing=True)
    return list(await session.scalars(query))


async def test_photo_is_queued_and_answered(bot: BotClient, session: AsyncSession) -> None:
    [reply] = await bot.send_file(image_bytes(), message_id=7)

    assert reply.text == "⏳ Обробляю чек..."
    [receipt] = await receipts(session)
    assert (receipt.status, receipt.source) == (ReceiptStatus.PENDING, "telegram")
    assert (receipt.tg_chat_id, receipt.tg_message_id) == (42, 7)
    assert receipt.tg_reply_message_id is not None


async def test_the_same_receipt_again(bot: BotClient, session: AsyncSession, process) -> None:
    data = image_bytes()
    await bot.send_file(data)
    [waiting] = await bot.send_file(data)
    assert waiting.text == "⏳ Цей чек уже в обробці."

    await process()
    [known] = await bot.send_file(data)
    assert "вже додано" in known.text and "6,35 €" in known.text and "/expenses/" in known.text
    assert len(await receipts(session)) == 1


async def test_sending_a_failed_receipt_again_retries_it(
    bot: BotClient, session: AsyncSession, process
) -> None:
    data = image_bytes()
    await bot.send_file(data)
    await process(None)

    [reply] = await bot.send_file(data, message_id=9)

    assert reply.text == "⏳ Обробляю чек..."
    [receipt] = await receipts(session)
    assert (receipt.status, receipt.tg_message_id) == (ReceiptStatus.PENDING, 9)


async def test_pdf_document(bot: BotClient, session: AsyncSession) -> None:
    [reply] = await bot.send_file(b"%PDF-1.4\n%%EOF", mime_type="application/pdf")

    assert reply.text == "⏳ Обробляю чек..."
    assert (await receipts(session))[0].mime_type == "application/pdf"


@pytest.mark.parametrize(
    ("data", "mime_type", "size", "answer"),
    [
        (b"zip", "application/zip", None, "фото чека"),
        (b"big", "application/pdf", 2 * 1024 * 1024, "завеликий"),
        (b"not really a picture", "image/png", None, "Підтримуються"),
    ],
)
async def test_unsupported_files(
    bot: BotClient, session: AsyncSession, data: bytes, mime_type: str, size: int, answer: str
) -> None:
    [reply] = await bot.send_file(data, mime_type=mime_type, size=size)

    assert answer in reply.text
    assert await receipts(session) == []


async def test_album_gets_one_answer(bot: BotClient, session: AsyncSession) -> None:
    first, second = image_bytes(), image_bytes(size=(20, 30))
    albums = bot.dispatcher["albums"]
    quiet = asyncio.Event()  # the album is "complete" only when the test says so

    async def wait_for_the_test(seconds: float) -> None:
        await quiet.wait()

    albums.sleep = wait_for_the_test
    for number, data in enumerate((first, second, first), 1):
        assert await bot.send_file(data, group="g", message_id=number) == []
    quiet.set()

    await albums.wait()

    [reply] = bot.session.sent
    assert "Прийнято 2 чеки" in reply.text and "раніше: 1" in reply.text
    assert [receipt.tg_reply_message_id for receipt in await receipts(session)] == [None, None]

from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bot.notifier import BotNotifier
from app.db.models import Category, Expense, Receipt, ReceiptStatus
from app.receipts.extractors.base import ExtractedItem, ExtractedReceipt
from app.receipts.pipeline import RecognitionPipeline
from app.receipts.storage import LocalStorage
from app.receipts.worker import ReceiptWorker
from tests.images import image_bytes
from tests.integration.bot import BotClient


def result(items: int = 1, confidence: float = 1.0) -> ExtractedReceipt:
    return ExtractedReceipt(
        merchant="Lidl",
        purchased_at=datetime(2026, 12, 12, 12, 19),
        total=Decimal("1248.50"),
        currency="UAH",
        items=[ExtractedItem(name=f"Товар {n}", total=Decimal(1)) for n in range(items)],
        confidence=confidence,
    )


class Fake:
    name = "ocr"

    def __init__(self, found: ExtractedReceipt | None) -> None:
        self.found = found

    async def extract(self, file: bytes, mime_type: str) -> ExtractedReceipt | None:
        return self.found


class Chat:
    """A user sending a receipt and the worker answering."""

    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession], path: Path) -> None:
        self.sessionmaker, self.path = sessionmaker, path
        self.bot = BotClient(sessionmaker, storage_dir=path)

    async def process(self, found: ExtractedReceipt | None) -> Any:
        """Run the worker; return the message the user ends up with."""
        worker = ReceiptWorker(
            self.sessionmaker,
            LocalStorage(self.path),
            RecognitionPipeline([Fake(found)]),
            notifier=BotNotifier(self.bot.bot, self.sessionmaker),
        )
        await worker.run_once()
        return self.bot.session.sent[-1]

    async def receive(self, found: ExtractedReceipt | None) -> Any:
        await self.bot.send_file(image_bytes())
        return await self.process(found)


@pytest.fixture
def chat(sessionmaker: async_sessionmaker[AsyncSession], tmp_path: Path) -> Chat:
    return Chat(sessionmaker, tmp_path)


@pytest.fixture
async def categories(session: AsyncSession) -> dict[str, int]:
    rows = [Category(name="Інше", icon="📦"), Category(name="Подарунки", icon="🎁")]
    session.add_all(rows)
    await session.commit()
    return {row.name: row.id for row in rows}


def buttons(message: Any) -> dict[str, str]:
    rows = message.reply_markup.inline_keyboard if message.reply_markup else []
    return {button.text: button.callback_data for row in rows for button in row}


def stored(root: Path) -> list[Path]:
    return [path for path in root.rglob("*") if path.is_file()]


async def one(session: AsyncSession, model: type[Any]) -> Any:
    return await session.scalar(select(model).execution_options(populate_existing=True))


async def test_the_processing_message_becomes_the_result(
    chat: Chat, categories: dict[str, int]
) -> None:
    message = await chat.receive(result(items=12, confidence=0.7))

    assert type(message).__name__ == "EditMessageText" and message.message_id == 1001
    assert "🧾 Lidl · 12.12.2026 12:19" in message.text
    assert "💸 1 248,50 ₴ · 📦 Інше" in message.text
    assert "… ще позицій: 4" in message.text and "Перевір" in message.text
    assert list(buttons(message)) == [
        "✅ Підтвердити",
        "🏷 Категорія",
        "✏️ Сума",
        "📅 Дата",
        "📋 Усі позиції",
        "🗑 Видалити",
    ]

    full, _ = await chat.bot.press(buttons(message)["📋 Усі позиції"])
    assert "Товар 11" in full.text


async def test_confirm_and_change_category(
    chat: Chat, session: AsyncSession, categories: dict[str, int]
) -> None:
    message = await chat.receive(result())

    confirmed, _ = await chat.bot.press(buttons(message)["✅ Підтвердити"])
    assert "✅ Підтверджено" in confirmed.text and "✅ Підтвердити" not in buttons(confirmed)

    choose, _ = await chat.bot.press(buttons(message)["🏷 Категорія"])
    changed, _ = await chat.bot.press(buttons(choose)["🎁 Подарунки"])

    assert "🎁 Подарунки" in changed.text
    assert (await one(session, Expense)).category_id == categories["Подарунки"]
    assert (await one(session, Receipt)).status == ReceiptStatus.CONFIRMED


async def test_typed_amount_and_date(
    chat: Chat, session: AsyncSession, categories: dict[str, int]
) -> None:
    message = await chat.receive(result())

    [question, _] = await chat.bot.press(buttons(message)["✏️ Сума"])
    assert "Напиши суму" in question.text
    [wrong] = await chat.bot.send("багато")
    assert "Не зрозумів" in wrong.text
    [card] = await chat.bot.send("6,35 EUR")
    assert "6,35 €" in card.text

    await chat.bot.press(buttons(card)["📅 Дата"])
    [dated] = await chat.bot.send("01.12.2026")
    assert "01.12.2026 12:19" in dated.text
    expense = await one(session, Expense)
    assert (expense.amount, expense.currency) == (Decimal("6.35"), "EUR")

    await chat.bot.press(buttons(dated)["✏️ Сума"])
    [cancelled] = await chat.bot.send("/cancel")
    assert cancelled.text == "Скасовано."
    await chat.bot.send("100")  # nothing is being asked any more: it is a new expense
    amounts = await session.scalars(select(Expense.amount).order_by(Expense.id))
    assert list(amounts) == [Decimal("6.35"), Decimal(100)]


async def test_delete_after_asking(
    chat: Chat, session: AsyncSession, categories: dict[str, int], tmp_path: Path
) -> None:
    message = await chat.receive(result())

    ask, _ = await chat.bot.press(buttons(message)["🗑 Видалити"])
    kept, _ = await chat.bot.press(buttons(ask)["Ні"])
    assert "Lidl" in kept.text

    gone, _ = await chat.bot.press(buttons(ask)["Так, видалити"])

    assert "видалено" in gone.text
    assert await one(session, Receipt) is None and (await one(session, Expense)).deleted_at
    assert not stored(tmp_path)


async def test_failed_receipt_retried(
    chat: Chat, session: AsyncSession, categories: dict[str, int]
) -> None:
    message = await chat.receive(None)
    assert "це не схоже на чек" in message.text and "як файл" in message.text

    waiting, _ = await chat.bot.press(buttons(message)["🔁 Спробувати ще"])
    assert waiting.text == "⏳ Обробляю чек..."
    done = await chat.process(result())

    assert done.message_id == 500 and "Lidl" in done.text  # the message with the button


async def test_failed_receipt_entered_by_hand(
    chat: Chat, session: AsyncSession, categories: dict[str, int]
) -> None:
    message = await chat.receive(None)

    await chat.bot.press(buttons(message)["✍️ Ввести вручну"])
    [card] = await chat.bot.send("80 грн")

    assert "80,00 ₴" in card.text and "✅ Підтверджено" in card.text
    assert (await one(session, Expense)).receipt_id == (await one(session, Receipt)).id


async def test_buttons_of_someone_elses_receipt(
    chat: Chat, session: AsyncSession, categories: dict[str, int]
) -> None:
    message = await chat.receive(result())

    for data in buttons(message).values():
        [answer] = await chat.bot.press(data, user_id=43)
        assert answer.text == "Чек не знайдено" and answer.show_alert
    assert (await one(session, Receipt)).status == ReceiptStatus.PARSED

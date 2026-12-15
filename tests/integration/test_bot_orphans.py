"""Buttons whose message Telegram no longer has, and other rare paths of the bot."""

from pathlib import Path
from typing import Any

import pytest
from aiogram.types import Message, User
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bot.keyboards.expenses import AddStep
from app.bot.keyboards.receipts import ReceiptAction
from app.bot.middlewares.user import UserMiddleware
from app.bot.notifier import BotNotifier
from app.db.models import Category, Receipt, ReceiptStatus
from app.db.models import User as UserRow
from app.receipts.pipeline import RecognitionPipeline
from app.receipts.storage import LocalStorage
from app.receipts.worker import ReceiptWorker
from tests.images import image_bytes
from tests.integration.bot import BotClient
from tests.integration.test_bot_edges import Fake, buttons, recognised


@pytest.fixture
def bot(sessionmaker: async_sessionmaker[AsyncSession], tmp_path: Path) -> BotClient:
    return BotClient(sessionmaker, storage_dir=tmp_path)


@pytest.fixture(autouse=True)
async def categories(session: AsyncSession) -> None:
    session.add(Category(name="Інше", icon="📦"))
    await session.commit()


def answered(sent: list[Any]) -> list[str]:
    return [type(method).__name__ for method in sent]


async def typed_expense(bot: BotClient) -> dict[str, str]:
    [card] = await bot.send("250 кава")
    return buttons(card)


@pytest.mark.parametrize("button", ["🏷 Категорія", "✏️ Сума", "📅 Дата"])
async def test_expense_buttons_without_a_message_only_answer(bot: BotClient, button: str) -> None:
    pressed = await typed_expense(bot)

    sent = await bot.press(pressed[button], orphan=True)

    assert answered(sent) == ["AnswerCallbackQuery"]


async def test_skipping_a_note_and_other_date_without_a_message(bot: BotClient) -> None:
    await bot.send("/add")
    [choose] = await bot.send("80")
    noted, _ = await bot.press(buttons(choose)["📦 Інше"])

    skipped = await bot.press(buttons(noted)["Пропустити"], orphan=True)
    await bot.press(buttons(noted)["Пропустити"])  # now the date is asked
    other = await bot.press(AddStep(step="other").pack(), orphan=True)

    assert answered(skipped) == ["AnswerCallbackQuery"]
    assert answered(other) == ["AnswerCallbackQuery"]


async def test_new_category_button_without_a_message(bot: BotClient) -> None:
    [listed] = await bot.send("/categories")

    sent = await bot.press(buttons(listed)["➕ Нова категорія"], orphan=True)

    assert answered(sent) == ["AnswerCallbackQuery"]


@pytest.mark.parametrize("button", ["🏷 Категорія", "✏️ Сума", "📅 Дата"])
async def test_receipt_buttons_without_a_message_only_answer(
    bot: BotClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    button: str,
) -> None:
    pressed = await recognised(bot, sessionmaker, tmp_path)

    sent = await bot.press(pressed[button], orphan=True)

    assert answered(sent) == ["AnswerCallbackQuery"]


async def test_retry_and_manual_entry_without_a_message(
    bot: BotClient, sessionmaker: async_sessionmaker[AsyncSession], tmp_path: Path
) -> None:
    pressed = await recognised(bot, sessionmaker, tmp_path, found=None)

    manual = await bot.press(pressed["✍️ Ввести вручну"], orphan=True)
    retried = await bot.press(pressed["🔁 Спробувати ще"], orphan=True)

    assert answered(manual) == ["AnswerCallbackQuery"]
    assert answered(retried) == ["AnswerCallbackQuery"]


async def test_choosing_a_category_for_a_receipt_without_an_expense(
    bot: BotClient,
    session: AsyncSession,
    sessionmaker: async_sessionmaker[AsyncSession],
    tmp_path: Path,
) -> None:
    pressed = await recognised(bot, sessionmaker, tmp_path, found=None)
    receipt = await session.scalar(select(Receipt))
    assert receipt is not None and receipt.status == ReceiptStatus.FAILED
    other = await session.scalar(select(Category))
    assert other is not None

    sent = await bot.press(
        ReceiptAction(action="category", receipt_id=receipt.id, value=other.id).pack()
    )

    assert "EditMessageText" in answered(sent)
    assert pressed  # the failed card had its buttons


@pytest.mark.parametrize("sender", [User(id=99, is_bot=True, first_name="Бот"), None])
async def test_only_people_become_users(session: AsyncSession, sender: User | None) -> None:
    seen: dict[str, Any] = {}

    async def handler(event: Any, data: dict[str, Any]) -> None:
        seen.update(data)

    await UserMiddleware()(
        handler, Message.model_construct(), {"event_from_user": sender, "session": session}
    )

    assert "user" not in seen
    assert await session.scalar(select(UserRow)) is None


async def test_the_duplicate_answer_links_to_the_expense_when_the_site_is_public(
    session: AsyncSession, sessionmaker: async_sessionmaker[AsyncSession], tmp_path: Path
) -> None:
    bot = BotClient(sessionmaker, storage_dir=tmp_path, frontend_url="https://app.example.com")
    data = image_bytes()
    await bot.send_file(data)
    worker = ReceiptWorker(
        sessionmaker,
        LocalStorage(tmp_path),
        RecognitionPipeline([Fake(None)]),
        notifier=BotNotifier(bot.bot, sessionmaker),
    )
    await worker.run_once()
    receipt = await session.scalar(select(Receipt))
    assert receipt is not None
    await bot.press(ReceiptAction(action="manual", receipt_id=receipt.id).pack())
    await bot.send("80")

    [known] = await bot.send_file(data)

    assert known.reply_markup is not None
    assert known.reply_markup.inline_keyboard[0][0].url.startswith("https://app.example.com/")


async def test_a_result_is_sent_as_a_new_message_when_there_is_nothing_to_edit(
    bot: BotClient,
    session: AsyncSession,
    sessionmaker: async_sessionmaker[AsyncSession],
    tmp_path: Path,
) -> None:
    await bot.send("/start")
    owner = await session.scalar(select(UserRow))
    assert owner is not None
    receipt = Receipt(
        user_id=owner.id,
        source="telegram",
        storage_key=await LocalStorage(tmp_path).save(b"x", ext="jpg"),
        mime_type="image/jpeg",
        size_bytes=1,
        sha256="b" * 64,
        tg_chat_id=42,
        tg_message_id=None,  # nothing to reply to, nothing to edit
    )
    session.add(receipt)
    await session.commit()
    before = len(bot.session.sent)

    await BotNotifier(bot.bot, sessionmaker).notify(receipt.id)

    sent = bot.session.sent[before:]
    assert answered(sent) == ["SendMessage"]
    assert sent[0].reply_parameters is None

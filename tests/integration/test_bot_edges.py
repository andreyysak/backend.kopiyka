"""What can go wrong around the bot: stale buttons, gone rows, Telegram refusals."""

import asyncio
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import EditMessageReplyMarkup, EditMessageText
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bot.albums import Albums, _receipts
from app.bot.cards import receipt_card
from app.bot.notifier import BotNotifier
from app.bot.routers.errors import GENERIC_MESSAGE, on_error
from app.db.models import (
    Category,
    Expense,
    Receipt,
    ReceiptItem,
    ReceiptSource,
    ReceiptStatus,
    User,
)
from app.receipts.extractors.base import ExtractedReceipt
from app.receipts.pipeline import RecognitionPipeline
from app.receipts.storage import LocalStorage
from app.receipts.worker import ReceiptWorker
from app.services.expenses import ExpenseService
from tests.images import image_bytes
from tests.integration.bot import BotClient

LIDL = ExtractedReceipt(merchant="Lidl", total=Decimal("6.35"), currency="EUR", confidence=1.0)


class Fake:
    name = "ocr"

    def __init__(self, found: ExtractedReceipt | None) -> None:
        self.found = found

    async def extract(self, file: bytes, mime_type: str) -> ExtractedReceipt | None:
        return self.found


@pytest.fixture
def bot(sessionmaker: async_sessionmaker[AsyncSession], tmp_path: Path) -> BotClient:
    return BotClient(sessionmaker, storage_dir=tmp_path)


@pytest.fixture(autouse=True)
async def categories(session: AsyncSession) -> None:
    session.add(Category(name="Інше", icon="📦"))
    await session.commit()


async def recognised(
    bot: BotClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    path: Path,
    found: ExtractedReceipt | None = LIDL,
) -> dict[str, str]:
    """Send a receipt, run the worker and return the buttons of the answer."""
    await bot.send_file(image_bytes())
    worker = ReceiptWorker(
        sessionmaker,
        LocalStorage(path),
        RecognitionPipeline([Fake(found)]),
        notifier=BotNotifier(bot.bot, sessionmaker),
    )
    await worker.run_once()
    return buttons(bot.session.sent[-1])


def buttons(message: Any) -> dict[str, str]:
    rows = message.reply_markup.inline_keyboard if message.reply_markup else []
    return {button.text: button.callback_data for row in rows for button in row}


async def remove_expenses(session: AsyncSession) -> None:
    """As if it was deleted on the web meanwhile."""
    await session.execute(update(Expense).values(deleted_at=func.now()))
    await session.commit()


def refuse(bot: BotClient, monkeypatch: pytest.MonkeyPatch, reason: str, kind: type) -> None:
    original = bot.session.make_request

    async def make_request(bot_: Any, method: Any, timeout: int | None = None) -> Any:  # noqa: ASYNC109
        if isinstance(method, kind):
            raise TelegramBadRequest(method=method, message=reason)
        return await original(bot_, method, timeout)

    monkeypatch.setattr(bot.session, "make_request", make_request)


# --- buttons and typed answers under a receipt


@pytest.mark.parametrize("button", ["✏️ Сума", "📅 Дата"])
async def test_editing_a_receipt_whose_expense_is_gone(
    bot: BotClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    session: AsyncSession,
    tmp_path: Path,
    button: str,
) -> None:
    pressed = await recognised(bot, sessionmaker, tmp_path)
    await remove_expenses(session)

    [answer] = await bot.press(pressed[button])

    assert "вже видалено" in answer.text and answer.show_alert


@pytest.mark.parametrize(("button", "typed"), [("✏️ Сума", "10"), ("📅 Дата", "01.12.2026")])
async def test_expense_removed_while_the_answer_was_typed(
    bot: BotClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    session: AsyncSession,
    tmp_path: Path,
    button: str,
    typed: str,
) -> None:
    pressed = await recognised(bot, sessionmaker, tmp_path)
    await bot.press(pressed[button])
    await remove_expenses(session)

    [answer] = await bot.send(typed)

    assert "вже видалено" in answer.text


async def test_unreadable_date_is_asked_again(
    bot: BotClient, sessionmaker: async_sessionmaker[AsyncSession], tmp_path: Path
) -> None:
    pressed = await recognised(bot, sessionmaker, tmp_path)
    await bot.press(pressed["📅 Дата"])

    [wrong] = await bot.send("колись")
    [card] = await bot.send("01.12.2026")

    assert "Не зрозумів дату" in wrong.text and "01.12.2026" in card.text


async def test_the_same_button_twice_is_not_an_error(
    bot: BotClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pressed = await recognised(bot, sessionmaker, tmp_path)
    refuse(bot, monkeypatch, "Bad Request: message is not modified", EditMessageText)

    [answer] = await bot.press(pressed["✅ Підтвердити"])

    assert answer.text is None  # the callback is simply acknowledged


async def test_another_telegram_refusal_is_reported(
    bot: BotClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    session: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pressed = await recognised(bot, sessionmaker, tmp_path)
    refuse(bot, monkeypatch, "Bad Request: chat not found", EditMessageText)

    [answer] = await bot.press(pressed["✅ Підтвердити"])

    assert answer.text == GENERIC_MESSAGE
    receipt = await session.scalar(select(Receipt))
    assert receipt is not None and receipt.status == ReceiptStatus.PARSED  # rolled back


async def test_buttons_under_a_typed_expense_survive_a_double_press(
    bot: BotClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    [card] = await bot.send("250 кава")
    refuse(bot, monkeypatch, "Bad Request: message is not modified", EditMessageText)

    [answer] = await bot.press(buttons(card)["✅ Підтвердити"])
    assert answer.text is None

    refuse(bot, monkeypatch, "Bad Request: chat not found", EditMessageText)
    [refused] = await bot.press(buttons(card)["✅ Підтвердити"])
    assert refused.text == GENERIC_MESSAGE


async def test_back_from_categories_keeps_the_expense(bot: BotClient) -> None:
    [card] = await bot.send("250 кава")
    [choose, _] = await bot.press(buttons(card)["🏷 Категорія"])
    assert isinstance(choose, EditMessageReplyMarkup)

    [back, _] = await bot.press(buttons(choose)["« Назад"])

    assert back.text == card.text


@pytest.mark.parametrize(
    ("button", "wrong", "reason"),
    [("✏️ Сума", "багато", "Не зрозумів суму"), ("📅 Дата", "колись", "Не зрозумів дату")],
)
async def test_bad_answer_while_editing_a_typed_expense(
    bot: BotClient, button: str, wrong: str, reason: str
) -> None:
    [card] = await bot.send("250 кава")
    await bot.press(buttons(card)[button])

    [answer] = await bot.send(wrong)

    assert reason in answer.text


async def test_bad_date_during_add(bot: BotClient, session: AsyncSession) -> None:
    await bot.send("/add")
    [choose] = await bot.send("80")
    await bot.press(buttons(choose)["📦 Інше"])
    await bot.send("обід")

    [answer] = await bot.send("31.02.2026")

    assert "Не зрозумів дату" in answer.text
    assert await session.scalar(select(func.count(Expense.id))) == 0


# --- what the card shows


async def card_of(
    session: AsyncSession, user: User, status: ReceiptStatus, **fields: Any
) -> tuple[str, Receipt]:
    receipt = Receipt(
        user_id=user.id,
        source=ReceiptSource.TELEGRAM,
        storage_key="x",
        mime_type="image/jpeg",
        size_bytes=1,
        sha256=status.value.ljust(64, "0"),
        status=status,
        items=fields.pop("items", []),
        **fields,
    )
    session.add(receipt)
    await session.flush()
    text, _ = await receipt_card(session, user, receipt)
    return text, receipt


@pytest.mark.parametrize(
    ("status", "fields", "shown"),
    [
        (ReceiptStatus.PENDING, {}, "Обробляю"),
        (ReceiptStatus.FAILED, {"error_message": "internal_error"}, "щось пішло не так"),
        (ReceiptStatus.DUPLICATE, {}, "вже додано"),
        (ReceiptStatus.PARSED, {}, "Витрату цього чека видалено"),
    ],
)
async def test_card_without_an_expense(
    session: AsyncSession, user: User, status: ReceiptStatus, fields: dict, shown: str
) -> None:
    text, _ = await card_of(session, user, status, **fields)

    assert shown in text


async def test_duplicate_card_shows_the_original(session: AsyncSession, user: User) -> None:
    original = Receipt(
        user_id=user.id,
        source=ReceiptSource.WEB,
        storage_key="x",
        mime_type="image/jpeg",
        size_bytes=1,
        sha256="f" * 64,
    )
    session.add(original)
    await session.flush()
    expense = await ExpenseService(session).create(user, amount=Decimal("42"), merchant="Billa")
    expense.receipt_id = original.id
    await session.flush()

    text, _ = await card_of(
        session, user, ReceiptStatus.DUPLICATE, raw_payload={"duplicate_of": original.id}
    )

    assert "Billa" in text and "42,00" in text


async def test_long_names_quantities_and_very_long_receipts(
    session: AsyncSession, user: User
) -> None:
    items = [
        ReceiptItem(position=n, name="Дуже " * 20, quantity=Decimal("1.414"), total=Decimal(5))
        for n in range(1, 200)
    ]
    receipt = Receipt(
        user_id=user.id,
        source=ReceiptSource.TELEGRAM,
        storage_key="x",
        mime_type="image/jpeg",
        size_bytes=1,
        sha256="e" * 64,
        status=ReceiptStatus.PARSED,
        items=items,
    )
    session.add(receipt)
    await session.flush()
    expense = await ExpenseService(session).create(user, amount=Decimal(995))
    expense.receipt_id = receipt.id
    await session.flush()

    text, _ = await receipt_card(session, user, receipt, all_items=True)

    assert "… ×1,414" in text and "ще позицій:" in text and len(text) < 4096


# --- the notifier


async def test_nothing_is_sent_for_a_web_or_deleted_receipt(
    bot: BotClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    session: AsyncSession,
    user: User,
) -> None:
    _, receipt = await card_of(session, user, ReceiptStatus.FAILED)
    await session.commit()
    notifier = BotNotifier(bot.bot, sessionmaker)

    await notifier.notify(receipt.id)  # no Telegram chat
    await notifier.notify(999_999)

    assert bot.session.sent == []


async def test_a_removed_processing_message_gets_a_new_reply(
    bot: BotClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    refuse(bot, monkeypatch, "Bad Request: message to edit not found", EditMessageText)

    await recognised(bot, sessionmaker, tmp_path)

    sent = bot.session.sent[-1]
    assert "Lidl" in sent.text and sent.reply_parameters.message_id == 1


# --- errors and albums


async def test_unexpected_errors_are_hidden_from_the_user() -> None:
    sent: list[str] = []

    async def answer(text: str, **kwargs: Any) -> None:
        sent.append(text)

    update_ = SimpleNamespace(message=SimpleNamespace(answer=answer), callback_query=None)
    await on_error(SimpleNamespace(exception=RuntimeError("secret"), update=update_))  # type: ignore[arg-type]
    other = SimpleNamespace(message=None, callback_query=None)
    await on_error(SimpleNamespace(exception=RuntimeError("secret"), update=other))  # type: ignore[arg-type]

    assert sent == [GENERIC_MESSAGE]


@pytest.mark.parametrize(
    ("count", "text"),
    [(1, "1 чек"), (3, "3 чеки"), (5, "5 чеків"), (11, "11 чеків"), (12, "12 чеків"),
     (21, "21 чек"), (22, "22 чеки")],
)  # fmt: skip
def test_album_plurals(count: int, text: str) -> None:
    assert _receipts(count) == text


async def test_album_report_waits_for_slow_files_and_skips_failures() -> None:
    answers: list[str] = []

    async def answer(text: str) -> None:
        answers.append(text)

    message: Any = SimpleNamespace(chat=SimpleNamespace(id=1), media_group_id="g", answer=answer)
    albums = Albums(quiet_period=0.01)

    with albums.receiving(message):  # still downloading when the quiet period ends
        await asyncio.sleep(0.03)
        assert answers == []
    await albums.wait()

    assert answers == []  # every file failed: each was answered on its own

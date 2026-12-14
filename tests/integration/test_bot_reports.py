import asyncio
from pathlib import Path
from typing import Any

import pytest
from aiogram import Bot, Dispatcher
from aiogram.exceptions import TelegramAPIError
from aiogram.methods import SetMyCommands
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import main as app_main
from app.bot.routers.reports import COMMANDS
from app.db.models import Category
from tests.integration.bot import BotClient


@pytest.fixture
def bot(sessionmaker: async_sessionmaker[AsyncSession], tmp_path: Path) -> BotClient:
    return BotClient(sessionmaker, storage_dir=tmp_path)


@pytest.fixture(autouse=True)
async def categories(session: AsyncSession) -> None:
    session.add(Category(name="Інше", icon="📦"))
    await session.commit()


def buttons(message: Any) -> dict[str, str]:
    rows = message.reply_markup.inline_keyboard if message.reply_markup else []
    return {button.text: button.callback_data for row in rows for button in row}


@pytest.mark.parametrize(
    ("command", "title"), [("today", "Сьогодні"), ("week", "Тиждень"), ("month", "Місяць")]
)
async def test_report_commands(bot: BotClient, command: str, title: str) -> None:
    await bot.send("250 кава")

    [report] = await bot.send(f"/{command}")

    assert f"📊 {title}:" in report.text and "💸 250,00 ₴" in report.text
    assert "📦 Інше — 250,00 ₴ (100%)" in report.text and f"• {title}" in buttons(report)


async def test_switching_the_period_edits_the_message(bot: BotClient) -> None:
    [report] = await bot.send("/today")

    month, _ = await bot.press(buttons(report)["Місяць"])

    assert type(month).__name__ == "EditMessageText"
    assert "📊 Місяць:" in month.text and "• Місяць" in buttons(month)


async def test_new_category(bot: BotClient, session: AsyncSession) -> None:
    [listed] = await bot.send("/categories")
    assert "📦 Інше" in listed.text

    [question, _] = await bot.press(buttons(listed)["➕ Нова категорія"])
    assert "назву" in question.text
    [long] = await bot.send("я" * 101)
    [taken] = await bot.send("інше")
    [added] = await bot.send("🐶 Собака")
    [listed] = await bot.send("/categories")

    assert "від 1 до 100" in long.text and "вже існує" in taken.text
    assert added.text == "✅ Додано категорію 🐶 Собака"
    assert "🐶 Собака (своя)" in listed.text
    category = await session.scalar(select(Category).where(Category.name == "Собака"))
    assert category is not None and category.icon == "🐶"


async def test_new_category_can_be_cancelled(bot: BotClient) -> None:
    [listed] = await bot.send("/categories")
    await bot.press(buttons(listed)["➕ Нова категорія"])
    await bot.send("/cancel")

    [card] = await bot.send("250 кава")

    assert "250,00 ₴" in card.text  # an expense again, not a category name


async def test_help(bot: BotClient) -> None:
    [answer] = await bot.send("/help")

    assert all(f"/{item.command}" in answer.text for item in COMMANDS)


async def test_command_menu_is_set_on_startup(
    bot_commands: list[list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def polling(self: Dispatcher, *args: Any, **kwargs: Any) -> None:
        await asyncio.Event().wait()

    monkeypatch.setattr(Dispatcher, "start_polling", polling)
    app = app_main.create_app()

    async with app.router.lifespan_context(app):
        pass

    assert bot_commands == [[item.command for item in COMMANDS]]


async def test_a_failing_menu_does_not_stop_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    async def refuse(self: Bot, commands: list, **kwargs: Any) -> bool:
        raise TelegramAPIError(method=SetMyCommands(commands=commands), message="down")

    monkeypatch.setattr(Bot, "set_my_commands", refuse)

    await app_main._set_commands(Bot("123456:test-token"))

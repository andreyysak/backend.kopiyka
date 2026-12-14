from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import Category, Expense, ExpenseSource, User
from tests.integration.bot import BotClient


@pytest.fixture
def bot(sessionmaker: async_sessionmaker[AsyncSession], tmp_path: Path) -> BotClient:
    return BotClient(sessionmaker, storage_dir=tmp_path)


@pytest.fixture
async def categories(session: AsyncSession) -> dict[str, int]:
    rows = [
        Category(name=name, icon=icon)
        for name, icon in (("Інше", "📦"), ("Кафе та ресторани", "🍽"), ("Подарунки", "🎁"))
    ]
    session.add_all(rows)
    await session.commit()
    return {row.name: row.id for row in rows}


def buttons(message: Any) -> dict[str, str]:
    rows = message.reply_markup.inline_keyboard if message.reply_markup else []
    return {button.text: button.callback_data for row in rows for button in row}


async def saved(session: AsyncSession) -> list[Expense]:
    query = select(Expense).order_by(Expense.id).execution_options(populate_existing=True)
    return list(await session.scalars(query))


def day(expense: Expense) -> str:
    return expense.spent_at.astimezone(ZoneInfo("Europe/Kyiv")).strftime("%d.%m.%Y")


def days_ago(count: int) -> str:
    return (datetime.now(ZoneInfo("Europe/Kyiv")) - timedelta(days=count)).strftime("%d.%m.%Y")


async def test_one_message(
    bot: BotClient, session: AsyncSession, categories: dict[str, int]
) -> None:
    [card] = await bot.send("вчора 250 кава")

    assert "250,00 ₴ · 🍽 Кафе та ресторани" in card.text and "📝 кава" in card.text
    [expense] = await saved(session)
    assert (expense.amount, expense.currency, expense.note) == (Decimal(250), "UAH", "кава")
    assert expense.source == ExpenseSource.MANUAL_BOT
    assert day(expense) == days_ago(1)

    confirmed, _ = await bot.press(buttons(card)["✅ Підтвердити"])
    assert "✅ Підтверджено" in confirmed.text and not buttons(confirmed)


@pytest.mark.parametrize("text", ["привіт", "01.01.2099 10 кава"])
async def test_other_text_gets_a_hint(bot: BotClient, session: AsyncSession, text: str) -> None:
    [answer] = await bot.send(text)

    assert "250 кава" in answer.text
    assert await saved(session) == []


async def test_chosen_category_is_remembered_for_the_note(
    bot: BotClient, session: AsyncSession, categories: dict[str, int]
) -> None:
    [card] = await bot.send("250 кава")

    choose, _ = await bot.press(buttons(card)["🏷 Категорія"])
    changed, _ = await bot.press(buttons(choose)["🎁 Подарунки"])
    [again] = await bot.send("90 Кава")

    assert "🎁 Подарунки" in changed.text and "🎁 Подарунки" in again.text


async def test_change_and_delete(
    bot: BotClient, session: AsyncSession, categories: dict[str, int]
) -> None:
    [card] = await bot.send("250 кава")

    await bot.press(buttons(card)["✏️ Сума"])
    [priced] = await bot.send("6,35 EUR")
    await bot.press(buttons(priced)["📅 Дата"])
    [dated] = await bot.send("01.12.2026")
    assert "6,35 €" in dated.text and "01.12.2026" in dated.text

    ask, _ = await bot.press(buttons(dated)["🗑 Видалити"])
    gone, _ = await bot.press(buttons(ask)["Так, видалити"])

    assert "видалено" in gone.text
    assert (await saved(session))[0].deleted_at is not None


async def test_add_step_by_step(
    bot: BotClient, session: AsyncSession, categories: dict[str, int]
) -> None:
    await bot.send("/add")
    [wrong] = await bot.send("багато")
    assert "Не зрозумів суму" in wrong.text
    [choose] = await bot.send("80 грн")
    [hint] = await bot.send("подарунки")
    assert "кнопкою" in hint.text

    noted, _ = await bot.press(buttons(choose)["🎁 Подарунки"])
    assert "нотатку" in noted.text
    [when] = await bot.send("квіти мамі")
    card, _ = await bot.press(buttons(when)["Вчора"])

    assert "80,00 ₴ · 🎁 Подарунки" in card.text and "📝 квіти мамі" in card.text
    [expense] = await saved(session)
    assert expense.source == ExpenseSource.MANUAL_BOT and day(expense) == days_ago(1)

    [outdated] = await bot.press(buttons(when)["Вчора"])
    assert outdated.show_alert and len(await saved(session)) == 1


async def test_add_without_note_on_another_date(
    bot: BotClient, session: AsyncSession, categories: dict[str, int]
) -> None:
    await bot.send("/add")
    [choose] = await bot.send("80")
    noted, _ = await bot.press(buttons(choose)["📦 Інше"])
    sent = await bot.press(buttons(noted)["Пропустити"])
    when = next(method for method in sent if getattr(method, "text", None))
    await bot.press(buttons(when)["Інша дата"])
    [card] = await bot.send("01.12.2026")

    assert "01.12.2026" in card.text and "📝" not in card.text
    assert (await saved(session))[0].note is None


@pytest.mark.parametrize("steps", [["/add"], ["/add", "80"]])
async def test_cancel(
    bot: BotClient, session: AsyncSession, categories: dict[str, int], steps: list[str]
) -> None:
    for step in steps:
        await bot.send(step)

    [answer] = await bot.send("/cancel")
    [nothing] = await bot.send("/cancel")

    assert answer.text == "Скасовано." and nothing.text == "Нема чого скасовувати."
    assert await saved(session) == []


async def test_buttons_of_someone_elses_expense(
    bot: BotClient, session: AsyncSession, categories: dict[str, int], user: User
) -> None:
    [card] = await bot.send("250 кава")

    for data in buttons(card).values():
        [answer] = await bot.press(data, user_id=43)
        assert answer.text == "Витрату не знайдено" and answer.show_alert
    assert (await saved(session))[0].deleted_at is None

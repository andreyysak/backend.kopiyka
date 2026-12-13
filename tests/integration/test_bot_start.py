import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import User
from tests.integration.bot import BotClient


async def count_users(session: AsyncSession) -> int:
    return await session.scalar(select(func.count()).select_from(User)) or 0


@pytest.mark.parametrize("text", ["/start", "/start some-payload"])
async def test_start_registers_the_user_once(
    sessionmaker: async_sessionmaker[AsyncSession], session: AsyncSession, text: str
) -> None:
    client = BotClient(sessionmaker)

    [reply] = await client.send(text, username="old")
    await client.send(text, username="new")

    assert "Привіт, Андрій" in reply.text
    assert await count_users(session) == 1
    assert await session.scalar(select(User.username)) == "new"


async def test_web_link_is_a_button_only_for_public_urls(
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    [local] = await BotClient(sessionmaker, frontend_url="http://localhost:4200").send("/start")
    [public] = await BotClient(sessionmaker, frontend_url="https://kopiyka.example").send("/start")

    assert local.reply_markup is None and "http://localhost:4200" in local.text
    assert public.reply_markup.inline_keyboard[0][0].url == "https://kopiyka.example"


async def test_start_is_ignored_in_groups(sessionmaker: async_sessionmaker[AsyncSession]) -> None:
    assert await BotClient(sessionmaker).send("/start", chat_type="supergroup") == []

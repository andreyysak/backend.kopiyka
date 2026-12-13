import re
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

from httpx import AsyncClient
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import LoginToken
from tests.integration.bot import BotClient


async def request_token(sessionmaker: async_sessionmaker[AsyncSession]) -> str:
    [reply] = await BotClient(sessionmaker).send("/web")
    link = re.search(r"http\S+", reply.text).group()  # type: ignore[union-attr]
    assert urlsplit(link).path == "/auth/callback"
    return parse_qs(urlsplit(link).query)["token"][0]


async def login(client: AsyncClient, token: str) -> tuple[int, str | None]:
    response = await client.post("/api/v1/auth/token-login", json={"token": token})
    return response.status_code, response.json().get("error", {}).get("code")


async def test_link_works_exactly_once(
    client: AsyncClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    session: AsyncSession,
) -> None:
    token = await request_token(sessionmaker)
    assert await session.scalar(select(LoginToken.token_hash)) != token  # only the hash is kept

    response = await client.post("/api/v1/auth/token-login", json={"token": token})

    assert response.status_code == 200
    assert response.json()["user"]["telegram_id"] == 42
    assert await login(client, token) == (401, "invalid_login_token")


async def test_expired_link_is_rejected(
    client: AsyncClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    session: AsyncSession,
) -> None:
    token = await request_token(sessionmaker)
    await session.execute(update(LoginToken).values(expires_at=func.now() - timedelta(seconds=1)))
    await session.commit()

    assert await login(client, token) == (401, "invalid_login_token")


async def test_unknown_token_is_rejected(client: AsyncClient) -> None:
    assert await login(client, "nope") == (401, "invalid_login_token")


async def test_public_frontend_gets_a_button(
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    [reply] = await BotClient(sessionmaker, frontend_url="https://kopiyka.example/").send("/web")

    url = reply.reply_markup.inline_keyboard[0][0].url
    assert url.startswith("https://kopiyka.example/auth/callback?token=")
    assert "http" not in reply.text
    assert reply.link_preview_options.is_disabled


async def test_no_link_in_groups(sessionmaker: async_sessionmaker[AsyncSession]) -> None:
    assert await BotClient(sessionmaker).send("/web", chat_type="group") == []

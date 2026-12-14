"""Flood protection, the daily receipt limit and the closed-testing list."""

from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bot.middlewares.limits import CLOSED, SLOW_DOWN
from app.core import telegram_auth
from app.core.config import Settings
from app.core.exceptions import PermissionDeniedError
from app.db.models import Expense, Receipt, User
from app.services.auth import AuthService
from tests.images import image_bytes
from tests.integration.bot import BotClient


def client_bot(
    sessionmaker: async_sessionmaker[AsyncSession], path: Path, **settings: Any
) -> BotClient:
    return BotClient(sessionmaker, storage_dir=path, **settings)


async def count(session: AsyncSession, model: type[Any]) -> int:
    return await session.scalar(select(func.count()).select_from(model)) or 0


async def test_a_flood_is_cut_off(
    sessionmaker: async_sessionmaker[AsyncSession], session: AsyncSession, tmp_path: Path
) -> None:
    bot = client_bot(sessionmaker, tmp_path, throttle_burst=2, throttle_rate=0.001)

    answers = [await bot.send("10 кава") for _ in range(4)]

    assert [len(sent) for sent in answers] == [1, 1, 1, 0]
    assert answers[2][0].text == SLOW_DOWN
    assert await count(session, Expense) == 2


async def test_strangers_are_refused_during_closed_testing(
    sessionmaker: async_sessionmaker[AsyncSession], session: AsyncSession, tmp_path: Path
) -> None:
    bot = client_bot(sessionmaker, tmp_path, allowed_telegram_ids="42, 43")

    [welcome] = await bot.send("/start")
    [refused] = await bot.send("/start", user_id=99)
    [pressed] = await bot.press("p:month", user_id=99)
    in_group = await bot.send("/start", user_id=99, chat_type="group")

    assert "Копійка" in welcome.text and refused.text == CLOSED
    assert pressed.text == CLOSED and pressed.show_alert and in_group == []
    assert await count(session, User) == 1  # no account for a stranger


async def test_daily_limit_in_the_bot(
    sessionmaker: async_sessionmaker[AsyncSession], session: AsyncSession, tmp_path: Path
) -> None:
    bot = client_bot(sessionmaker, tmp_path, receipts_daily_limit=1)
    first = image_bytes()

    await bot.send_file(first)
    [refused] = await bot.send_file(image_bytes(size=(61, 90)))
    [again] = await bot.send_file(first)  # already known: costs nothing

    assert "Денний ліміт чеків вичерпано: 1" in refused.text
    assert "уже в обробці" in again.text
    assert await count(session, Receipt) == 1

    await session.execute(update(Receipt).values(created_at=func.now() - timedelta(days=1)))
    await session.commit()
    [next_day] = await bot.send_file(image_bytes(size=(61, 90)))
    assert "Обробляю" in next_day.text


def stored(root: Path) -> list[Path]:
    return [path for path in root.rglob("*") if path.is_file()]


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(storage_dir=tmp_path, receipts_daily_limit=1)


async def test_daily_limit_in_the_api_keeps_nothing_of_the_request(
    client: AsyncClient, session: AsyncSession, auth_headers: dict[str, str], tmp_path: Path
) -> None:
    files = [
        ("files", (f"{width}.jpg", image_bytes(size=(width, 90)), "image/jpeg"))
        for width in (60, 61)
    ]

    response = await client.post("/api/v1/receipts", files=files, headers=auth_headers)

    assert response.status_code == 429
    assert response.json()["error"]["code"] == "daily_receipt_limit"
    assert not stored(tmp_path)


async def test_closed_testing_covers_the_web(
    session: AsyncSession, user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    auth = AuthService(session, Settings(allowed_telegram_ids="1"))
    monkeypatch.setattr(telegram_auth, "is_valid", lambda *args: True)
    stranger = type("Profile", (), {"id": 555})()

    with pytest.raises(PermissionDeniedError):
        await auth.login_with_telegram(stranger, {}, "hash")  # type: ignore[arg-type]
    with pytest.raises(PermissionDeniedError):  # a token issued before the list changed
        await auth.get_active_user(user.id)

    assert await count(session, User) == 1


@pytest.mark.parametrize(
    ("value", "allowed", "refused"),
    [("", [1, 2], []), ("1,2", [1, 2], [3]), (" 7 ", [7], [1])],
)
def test_allow_list_setting(
    monkeypatch: pytest.MonkeyPatch, value: str, allowed: list[int], refused: list[int]
) -> None:
    monkeypatch.setenv("ALLOWED_TELEGRAM_IDS", value)
    settings = Settings()

    assert all(settings.is_allowed(user) for user in allowed)
    assert not any(settings.is_allowed(user) for user in refused)

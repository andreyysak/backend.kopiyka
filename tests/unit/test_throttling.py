from typing import Any

from aiogram.types import TelegramObject

from app.bot.middlewares import limits
from app.bot.middlewares.limits import ThrottlingMiddleware


class Clock:
    now = 100.0

    def __call__(self) -> float:
        return self.now


async def handler(event: TelegramObject, data: dict[str, Any]) -> str:
    return "handled"


def sender(user_id: int) -> dict[str, Any]:
    return {"event_from_user": type("User", (), {"id": user_id})()}


async def test_tokens_come_back_with_time(monkeypatch: Any) -> None:
    refused: list[str] = []

    async def refuse(update: Any, text: str) -> None:
        refused.append(text)

    monkeypatch.setattr(limits, "_refuse", refuse)
    monkeypatch.setattr(limits, "Update", object)  # the event itself is not looked at
    clock = Clock()
    throttle = ThrottlingMiddleware(rate=0.5, burst=2, clock=clock)

    async def send(user_id: int = 1) -> Any:
        return await throttle(handler, TelegramObject(), sender(user_id))

    assert [await send() for _ in range(4)] == ["handled", "handled", None, None]
    assert await send(2) == "handled"  # everyone has their own bucket
    assert len(refused) == 1  # one warning per flood

    clock.now += 2  # one token at half a message a second
    assert [await send(), await send()] == ["handled", None]
    assert len(refused) == 2

    clock.now += 1000  # never more than the burst
    assert [await send() for _ in range(3)] == ["handled", "handled", None]


async def test_updates_without_a_sender_pass() -> None:
    throttle = ThrottlingMiddleware(rate=1, burst=1)

    assert await throttle(handler, TelegramObject(), {}) == "handled"
    assert await throttle(handler, TelegramObject(), {}) == "handled"


async def test_idle_users_are_forgotten(monkeypatch: Any) -> None:
    monkeypatch.setattr(limits, "MAX_BUCKETS", 2)
    clock = Clock()
    throttle = ThrottlingMiddleware(rate=1, burst=5, clock=clock)

    await throttle(handler, TelegramObject(), sender(1))
    clock.now += 10
    await throttle(handler, TelegramObject(), sender(2))
    await throttle(handler, TelegramObject(), sender(3))

    assert set(throttle.buckets) == {2, 3}

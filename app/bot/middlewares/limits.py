"""Who may talk to the bot and how often. Runs before the database is touched."""

import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from aiogram import BaseMiddleware
from aiogram.enums import ChatType
from aiogram.types import TelegramObject, Update

from app.core.config import Settings

CLOSED = "🔒 Бот поки в закритому тестуванні."
SLOW_DOWN = "⏳ Забагато повідомлень. Зачекай кілька секунд і надішли ще раз."
MAX_BUCKETS = 10_000

Handler = Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]]


async def _refuse(update: Update, text: str) -> None:
    """In private only: a group must not be flooded with refusals."""
    if update.callback_query:  # also stops the spinner on the button
        await update.callback_query.answer(text, show_alert=True)
    elif update.message and update.message.chat.type == ChatType.PRIVATE:
        await update.message.answer(text)


class AllowListMiddleware(BaseMiddleware):
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def __call__(self, handler: Handler, event: TelegramObject, data: dict[str, Any]) -> Any:
        sender = data.get("event_from_user")
        if sender is None or self.settings.is_allowed(sender.id):
            return await handler(event, data)
        assert isinstance(event, Update)
        await _refuse(event, CLOSED)
        return None


@dataclass
class Bucket:
    tokens: float
    updated: float
    warned: bool = False


class ThrottlingMiddleware(BaseMiddleware):
    """A token bucket per user: a burst is fine, a steady flood is dropped.

    In memory, which is enough for the single process the bot runs in.
    """

    def __init__(
        self, rate: float, burst: int, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.rate, self.burst, self.clock = rate, burst, clock
        self.buckets: dict[int, Bucket] = {}

    async def __call__(self, handler: Handler, event: TelegramObject, data: dict[str, Any]) -> Any:
        sender = data.get("event_from_user")
        if sender is None:
            return await handler(event, data)
        bucket = self._refill(sender.id)
        if bucket.tokens >= 1:
            bucket.tokens -= 1
            bucket.warned = False
            return await handler(event, data)
        if not bucket.warned:  # once per flood
            bucket.warned = True
            assert isinstance(event, Update)
            await _refuse(event, SLOW_DOWN)
        return None

    def _refill(self, user_id: int) -> Bucket:
        now = self.clock()
        bucket = self.buckets.get(user_id)
        if bucket is None:
            if len(self.buckets) >= MAX_BUCKETS:
                self._forget_idle(now)
            bucket = self.buckets[user_id] = Bucket(float(self.burst), now)
        bucket.tokens = min(self.burst, bucket.tokens + (now - bucket.updated) * self.rate)
        bucket.updated = now
        return bucket

    def _forget_idle(self, now: float) -> None:
        full_after = self.burst / self.rate  # such a bucket is the same as a new one
        self.buckets = {
            user_id: bucket
            for user_id, bucket in self.buckets.items()
            if now - bucket.updated < full_after
        }

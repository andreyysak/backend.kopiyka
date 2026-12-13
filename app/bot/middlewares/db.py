from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


class DbSessionMiddleware(BaseMiddleware):
    """Gives handlers `session`: commit on success, rollback on error.

    Coroutine functions appended to `after_commit` run once the changes are saved.
    """

    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession]) -> None:
        self.sessionmaker = sessionmaker

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        after_commit: list[Callable[[], Awaitable[None]]] = []
        async with self.sessionmaker() as session, session.begin():
            data["session"] = session
            data["after_commit"] = after_commit
            result = await handler(event, data)
        for action in after_commit:
            await action()
        return result

from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject

from app.services.users import UserService


class UserMiddleware(BaseMiddleware):
    """Gives handlers `user`. Must run after `DbSessionMiddleware`."""

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        sender = data.get("event_from_user")
        if sender is not None and not sender.is_bot:
            data["user"] = await UserService(data["session"]).get_or_create_from_telegram(sender)
        return await handler(event, data)

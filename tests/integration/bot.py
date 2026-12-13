"""Drive the real dispatcher with fake Telegram updates; nothing leaves the process."""

from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from typing import Any

from aiogram import Bot, Dispatcher
from aiogram.client.session.base import BaseSession
from aiogram.methods import TelegramMethod
from aiogram.types import Chat, Message, MessageEntity, Update, User
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bot.setup import create_dispatcher
from app.core.config import Settings


class RecordingSession(BaseSession):
    def __init__(self) -> None:
        super().__init__()
        self.sent: list[Any] = []

    async def make_request(
        self,
        bot: Bot,
        method: TelegramMethod[Any],
        timeout: int | None = None,  # noqa: ASYNC109 (signature of the base class)
    ) -> None:
        self.sent.append(method)

    async def stream_content(self, *args: Any, **kwargs: Any) -> AsyncGenerator[bytes]:
        yield b""

    async def close(self) -> None: ...


class BotClient:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession], **settings: Any) -> None:
        self.session = RecordingSession()
        self.bot = Bot("123456:test-token", session=self.session)
        self.dispatcher: Dispatcher = create_dispatcher(sessionmaker, Settings(**settings))

    async def send(
        self, text: str, *, user_id: int = 42, chat_type: str = "private", **profile: Any
    ) -> list[Any]:
        """Send a message to the bot and return what it did in response."""
        before = len(self.session.sent)
        command = text.split()[0]
        sender = User(id=user_id, is_bot=False, first_name="Андрій", **profile)
        message = Message(
            message_id=1,
            date=datetime.now(UTC),
            chat=Chat(id=user_id if chat_type == "private" else -100, type=chat_type),
            from_user=sender,
            text=text,
            entities=[MessageEntity(type="bot_command", offset=0, length=len(command))],
        )
        await self.dispatcher.feed_update(self.bot, Update(update_id=1, message=message))
        return self.session.sent[before:]

"""Drive the real dispatcher with fake Telegram updates; nothing leaves the process."""

from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from typing import Any

from aiogram import Bot, Dispatcher
from aiogram.client.session.base import BaseSession
from aiogram.methods import EditMessageText, GetFile, SendMessage, TelegramMethod
from aiogram.types import (
    CallbackQuery,
    Chat,
    Document,
    File,
    Message,
    MessageEntity,
    PhotoSize,
    Update,
    User,
)
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bot.setup import create_dispatcher
from app.core.config import Settings


class RecordingSession(BaseSession):
    def __init__(self) -> None:
        super().__init__()
        self.sent: list[Any] = []
        self.files: dict[str, bytes] = {}  # what Telegram would let the bot download

    async def make_request(
        self,
        bot: Bot,
        method: TelegramMethod[Any],
        timeout: int | None = None,  # noqa: ASYNC109 (signature of the base class)
    ) -> Any:
        if isinstance(method, GetFile):
            return File(file_id=method.file_id, file_unique_id="u", file_path=method.file_id)
        self.sent.append(method)
        if isinstance(method, SendMessage | EditMessageText):
            chat = Chat(id=int(method.chat_id), type="private")
            return Message(
                message_id=1000 + len(self.sent),
                date=datetime.now(UTC),
                chat=chat,
                text=method.text,
            )
        return True

    async def stream_content(self, url: str, *args: Any, **kwargs: Any) -> AsyncGenerator[bytes]:
        yield self.files[url.rsplit("/", 1)[-1]]

    async def close(self) -> None: ...


class BotClient:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession], **settings: Any) -> None:
        self.session = RecordingSession()
        self.bot = Bot("123456:test-token", session=self.session)
        self.dispatcher: Dispatcher = create_dispatcher(sessionmaker, Settings(**settings))
        self._updates = 0

    async def feed(self, **update: Any) -> list[Any]:
        before = len(self.session.sent)
        self._updates += 1
        await self.dispatcher.feed_update(self.bot, Update(update_id=self._updates, **update))
        return self.session.sent[before:]

    async def send_file(
        self,
        data: bytes,
        *,
        mime_type: str | None = None,
        size: int | None = None,
        message_id: int = 1,
        group: str | None = None,
        user_id: int = 42,
    ) -> list[Any]:
        """A photo, or a document when `mime_type` is given."""
        file_id = f"file{len(self.session.files)}"
        self.session.files[file_id] = data
        size = len(data) if size is None else size
        content: dict[str, Any] = {
            "photo": [
                PhotoSize(file_id="small", file_unique_id="s", width=90, height=90),
                PhotoSize(
                    file_id=file_id, file_unique_id="b", width=900, height=900, file_size=size
                ),
            ]
        }
        if mime_type:
            content = {
                "document": Document(
                    file_id=file_id,
                    file_unique_id="d",
                    file_name="чек.pdf",
                    mime_type=mime_type,
                    file_size=size,
                )
            }
        message = Message(
            message_id=message_id,
            date=datetime.now(UTC),
            chat=Chat(id=user_id, type="private"),
            from_user=User(id=user_id, is_bot=False, first_name="Андрій"),
            media_group_id=group,
            **content,
        )
        return await self.feed(message=message)

    async def press(self, data: str, *, user_id: int = 42, orphan: bool = False) -> list[Any]:
        """Press an inline button under one of the bot's messages.

        `orphan`: Telegram no longer has the message the button was under.
        """
        message = (
            None
            if orphan
            else Message(
                message_id=500,
                date=datetime.now(UTC),
                chat=Chat(id=user_id, type="private"),
                text="чек",
            )
        )
        sender = User(id=user_id, is_bot=False, first_name="Андрій")
        query = CallbackQuery(
            id="1", from_user=sender, chat_instance="1", data=data, message=message
        )
        return await self.feed(callback_query=query)

    async def send(
        self, text: str, *, user_id: int = 42, chat_type: str = "private", **profile: Any
    ) -> list[Any]:
        """Send a message to the bot and return what it did in response."""
        command = text.split()[0]
        sender = User(id=user_id, is_bot=False, first_name="Андрій", **profile)
        message = Message(
            message_id=1,
            date=datetime.now(UTC),
            chat=Chat(id=user_id if chat_type == "private" else -100, type=chat_type),
            from_user=sender,
            text=text,
            entities=[MessageEntity(type="bot_command", offset=0, length=len(command))]
            if command.startswith("/")
            else None,
        )
        return await self.feed(message=message)

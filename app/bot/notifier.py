"""Tell the Telegram user how recognition ended."""

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import ReplyParameters
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bot.cards import receipt_card
from app.db.models import User
from app.repositories.receipts import ReceiptRepository


class BotNotifier:
    def __init__(self, bot: Bot, sessionmaker: async_sessionmaker[AsyncSession]) -> None:
        self.bot = bot
        self.sessionmaker = sessionmaker

    async def notify(self, receipt_id: int) -> None:
        async with self.sessionmaker() as session:
            found = await ReceiptRepository(session).get(receipt_id)
            if found is None or found.tg_chat_id is None:  # deleted, or uploaded on the web
                return
            user = await session.get_one(User, found.user_id)
            receipt = await ReceiptRepository(session).get_for_user(receipt_id, user.id)
            assert receipt is not None
            text, markup = await receipt_card(session, user, receipt)
        chat_id, reply_to = found.tg_chat_id, found.tg_message_id

        if receipt.tg_reply_message_id:
            try:
                await self.bot.edit_message_text(
                    text=text,
                    chat_id=chat_id,
                    message_id=receipt.tg_reply_message_id,
                    reply_markup=markup,
                )
                return
            except TelegramBadRequest:  # the user removed that message: write a new one
                pass
        parameters = (
            ReplyParameters(message_id=reply_to, allow_sending_without_reply=True)
            if reply_to
            else None
        )
        await self.bot.send_message(chat_id, text, reply_markup=markup, reply_parameters=parameters)

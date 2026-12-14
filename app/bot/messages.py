"""Changing the bot's own messages."""

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message


async def show(query: CallbackQuery, text: str, markup: InlineKeyboardMarkup | None) -> None:
    """Replace the message under which the button was pressed."""
    if not isinstance(query.message, Message):  # too old for Telegram to hand over
        return
    try:
        await query.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as exc:  # a second press changes nothing
        if "not modified" not in exc.message:
            raise

from urllib.parse import urlsplit

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup


def link_keyboard(text: str, url: str) -> InlineKeyboardMarkup | None:
    """A URL button, or None: Telegram rejects buttons pointing at localhost."""
    host = urlsplit(url).hostname or ""
    if "." not in host or host.startswith(("127.", "0.")):
        return None
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=text, url=url)]])

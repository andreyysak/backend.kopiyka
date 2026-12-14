from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.bot.reports import TITLES
from app.services.analytics import Period


class ReportPeriod(CallbackData, prefix="p"):
    period: Period


def periods(current: Period) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=f"• {title}" if period is current else title,
                    callback_data=ReportPeriod(period=period).pack(),
                )
                for period, title in TITLES.items()
            ]
        ]
    )


NEW_CATEGORY = "category:new"


def new_category() -> InlineKeyboardMarkup:
    button = InlineKeyboardButton(text="➕ Нова категорія", callback_data=NEW_CATEGORY)
    return InlineKeyboardMarkup(inline_keyboard=[[button]])

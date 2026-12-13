from collections.abc import Sequence

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.db.models import Category


class ReceiptAction(CallbackData, prefix="r"):
    action: str
    receipt_id: int
    value: int = 0


Button = tuple[str, str]  # label, action


def keyboard(receipt_id: int, *rows: Sequence[Button]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=label,
                    callback_data=ReceiptAction(action=action, receipt_id=receipt_id).pack(),
                )
                for label, action in row
            ]
            for row in rows
            if row
        ]
    )


def categories_keyboard(receipt_id: int, categories: Sequence[Category]) -> InlineKeyboardMarkup:
    buttons = [
        InlineKeyboardButton(
            text=" ".join(filter(None, [category.icon, category.name])),
            callback_data=ReceiptAction(
                action="category", receipt_id=receipt_id, value=category.id
            ).pack(),
        )
        for category in categories
    ]
    rows = [buttons[start : start + 2] for start in range(0, len(buttons), 2)]
    rows.append(keyboard(receipt_id, [("« Назад", "back")]).inline_keyboard[0])
    return InlineKeyboardMarkup(inline_keyboard=rows)

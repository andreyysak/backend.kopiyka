from collections.abc import Callable, Sequence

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


def category_rows(
    categories: Sequence[Category], data: Callable[[int], str]
) -> list[list[InlineKeyboardButton]]:
    """Two categories in a row; `data` builds the callback data for a category id."""
    buttons = [
        InlineKeyboardButton(
            text=" ".join(filter(None, [category.icon, category.name])),
            callback_data=data(category.id),
        )
        for category in categories
    ]
    return [buttons[start : start + 2] for start in range(0, len(buttons), 2)]


def categories_keyboard(receipt_id: int, categories: Sequence[Category]) -> InlineKeyboardMarkup:
    rows = category_rows(
        categories,
        lambda category_id: ReceiptAction(
            action="category", receipt_id=receipt_id, value=category_id
        ).pack(),
    )
    rows.append(keyboard(receipt_id, [("« Назад", "back")]).inline_keyboard[0])
    return InlineKeyboardMarkup(inline_keyboard=rows)

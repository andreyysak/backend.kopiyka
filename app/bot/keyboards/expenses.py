from collections.abc import Sequence

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.bot.keyboards.receipts import Button, category_rows
from app.db.models import Category


class ExpenseAction(CallbackData, prefix="e"):
    """A button under a saved expense."""

    action: str
    expense_id: int
    value: int = 0


class AddStep(CallbackData, prefix="a"):
    """A choice made during /add."""

    step: str
    value: int = 0


def expense_keyboard(expense_id: int, *rows: Sequence[Button]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=label,
                    callback_data=ExpenseAction(action=action, expense_id=expense_id).pack(),
                )
                for label, action in row
            ]
            for row in rows
        ]
    )


def expense_categories(expense_id: int, categories: Sequence[Category]) -> InlineKeyboardMarkup:
    rows = category_rows(
        categories,
        lambda category_id: ExpenseAction(
            action="category", expense_id=expense_id, value=category_id
        ).pack(),
    )
    back = expense_keyboard(expense_id, [("« Назад", "back")]).inline_keyboard[0]
    return InlineKeyboardMarkup(inline_keyboard=[*rows, back])


def add_categories(categories: Sequence[Category]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=category_rows(
            categories,
            lambda category_id: AddStep(step="category", value=category_id).pack(),
        )
    )


def add_choices(*choices: tuple[str, str, int]) -> InlineKeyboardMarkup:
    """One row of (label, step, value)."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=label, callback_data=AddStep(step=step, value=value).pack()
                )
                for label, step, value in choices
            ]
        ]
    )

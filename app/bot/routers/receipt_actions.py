"""Buttons under a recognised receipt and the answers typed after them."""

import asyncio
import functools
from collections.abc import Awaitable, Callable

from aiogram import F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.cards import receipt_card
from app.bot.inputs import parse_amount, parse_moment
from app.bot.keyboards.receipts import ReceiptAction, categories_keyboard, keyboard
from app.core.config import Settings
from app.db.models import Receipt, ReceiptStatus, User
from app.receipts.storage import Storage
from app.services.categories import CategoryService
from app.services.expenses import ExpenseService
from app.services.receipts import ReceiptService

ASK_AMOUNT = "Напиши суму, наприклад 250,40 або 6.35 EUR. /cancel — скасувати."
ASK_DATE = "Напиши дату: 07.12.2026 або 07.12.2026 14:32. /cancel — скасувати."
BAD_AMOUNT = "Не зрозумів суму. " + ASK_AMOUNT
BAD_DATE = "Не зрозумів дату. " + ASK_DATE
CANCELLED = "Скасовано."
NOTHING_TO_EDIT = "Витрату цього чека вже видалено."


class Edit(StatesGroup):
    amount = State()
    date = State()


async def _show(query: CallbackQuery, text: str, markup: InlineKeyboardMarkup | None) -> None:
    """Replace the message under which the button was pressed."""
    if not isinstance(query.message, Message):  # too old for Telegram to hand over
        return
    try:
        await query.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as exc:  # a second press changes nothing
        if "not modified" not in exc.message:
            raise


async def on_action(
    query: CallbackQuery,
    callback_data: ReceiptAction,
    state: FSMContext,
    session: AsyncSession,
    user: User,
    settings: Settings,
    files: Storage,
    queued: asyncio.Event | None,
    after_commit: list[Callable[[], Awaitable[None]]],
) -> None:
    service = ReceiptService(session, files, settings, queued)
    receipt_id, action = callback_data.receipt_id, callback_data.action
    receipt = await service.get(user.id, receipt_id)  # someone else's: "not found"
    await state.clear()

    if action == "confirm":
        receipt = await service.confirm(user.id, receipt_id)
    elif action == "categories":
        categories = await CategoryService(session).list(user.id)
        if isinstance(query.message, Message):
            markup = categories_keyboard(receipt_id, categories)
            await query.message.edit_reply_markup(reply_markup=markup)
        await query.answer()
        return
    elif action == "category":
        if expense_id := await service.expense_id(receipt):
            await ExpenseService(session).update(
                user.id, expense_id, {"category_id": callback_data.value}
            )
    elif action in ("amount", "date"):
        if not await service.expense_id(receipt):
            await query.answer(NOTHING_TO_EDIT, show_alert=True)
            return
        await _ask(query, state, action, receipt_id)
        return
    elif action == "manual":
        await _ask(query, state, "amount", receipt_id)
        return
    elif action == "retry":
        receipt = await service.reprocess(user.id, receipt_id)
        if isinstance(query.message, Message):  # the notifier will edit this message
            receipt.tg_chat_id = query.message.chat.id
            receipt.tg_reply_message_id = query.message.message_id
    elif action == "delete":
        buttons = [("Так, видалити", "delete_yes"), ("Ні", "back")]
        await _show(query, "Видалити чек і його витрату?", keyboard(receipt_id, buttons))
        await query.answer()
        return
    elif action == "delete_yes":
        storage_key = await service.delete(user.id, receipt_id)
        after_commit.append(functools.partial(files.delete, storage_key))
        await _show(query, "🗑 Чек і витрату видалено.", None)
        await query.answer()
        return

    await _show(query, *await receipt_card(session, user, receipt, all_items=action == "items"))
    await query.answer()


async def _ask(query: CallbackQuery, state: FSMContext, field: str, receipt_id: int) -> None:
    await state.set_state(Edit.amount if field == "amount" else Edit.date)
    await state.update_data(receipt_id=receipt_id)
    if isinstance(query.message, Message):
        await query.message.answer(ASK_AMOUNT if field == "amount" else ASK_DATE)
    await query.answer()


async def on_cancel(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(CANCELLED)


async def _answer_with_card(
    message: Message, session: AsyncSession, user: User, receipt: Receipt
) -> None:
    text, markup = await receipt_card(session, user, receipt)
    await message.answer(text, reply_markup=markup)


async def on_amount(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    user: User,
    settings: Settings,
    files: Storage,
) -> None:
    parsed = parse_amount(message.text or "")
    if parsed is None:
        await message.answer(BAD_AMOUNT)
        return
    amount, currency = parsed
    receipt_id = (await state.get_data())["receipt_id"]
    await state.clear()
    service = ReceiptService(session, files, settings)
    receipt = await service.get(user.id, receipt_id)
    expense_id = await service.expense_id(receipt)
    if expense_id is None:
        if receipt.status != ReceiptStatus.FAILED:
            await message.answer(NOTHING_TO_EDIT)
            return
        receipt = await service.enter_manually(user, receipt_id, amount, currency)
    else:
        changes = {"amount": amount} | ({"currency": currency} if currency else {})
        await ExpenseService(session).update(user.id, expense_id, changes)
    await _answer_with_card(message, session, user, receipt)


async def on_date(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    user: User,
    settings: Settings,
    files: Storage,
) -> None:
    receipt_id = (await state.get_data())["receipt_id"]
    service = ReceiptService(session, files, settings)
    receipt = await service.get(user.id, receipt_id)
    expense_id = await service.expense_id(receipt)
    if expense_id is None:
        await state.clear()
        await message.answer(NOTHING_TO_EDIT)
        return
    expenses = ExpenseService(session)
    expense = await expenses.get(user.id, expense_id)
    moment = parse_moment(message.text or "", user.timezone, expense.spent_at)
    if moment is None:
        await message.answer(BAD_DATE)
        return
    await state.clear()
    await expenses.update(user.id, expense_id, {"spent_at": moment})
    await _answer_with_card(message, session, user, receipt)


def create_router() -> Router:
    router = Router(name="receipt_actions")
    router.message.filter(F.chat.type == ChatType.PRIVATE)
    router.callback_query.register(on_action, ReceiptAction.filter())
    router.message.register(on_cancel, Command("cancel"), StateFilter(Edit))
    typed = F.text & ~F.text.startswith("/")
    router.message.register(on_amount, Edit.amount, typed)
    router.message.register(on_date, Edit.date, typed)
    return router

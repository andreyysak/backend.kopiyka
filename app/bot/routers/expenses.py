"""Expenses typed by hand: one message like "250 кава", or step by step with /add."""

from datetime import datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from aiogram import F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.formatting import summary
from app.bot.inputs import ParsedExpense, parse_amount, parse_moment, parse_quick_expense
from app.bot.keyboards.expenses import (
    AddStep,
    ExpenseAction,
    add_categories,
    add_choices,
    expense_categories,
    expense_keyboard,
)
from app.db.models import Expense, ExpenseSource, User
from app.services.categories import CategoryService
from app.services.categorizer import Categorizer
from app.services.expenses import ExpenseService

HINT = "Не зрозумів. Напиши витрату одним повідомленням, наприклад «250 кава», або /add."
ASK_AMOUNT = "Напиши суму, наприклад 250,40 або 6.35 EUR. /cancel — скасувати."
ASK_DATE = "Напиши дату: 07.12.2026 або 07.12.2026 14:32. /cancel — скасувати."
BAD_AMOUNT = "Не зрозумів суму. " + ASK_AMOUNT
BAD_DATE = "Не зрозумів дату. " + ASK_DATE
ASK_CATEGORY = "Обери категорію:"
ASK_NOTE = "Додай нотатку або пропусти."
ASK_DAY = "Коли? Обери або напиши дату: 07.12.2026."
CANCELLED = "Скасовано."
NOTHING_TO_CANCEL = "Нема чого скасовувати."
OUTDATED = "Ця кнопка вже неактуальна."


class Add(StatesGroup):
    amount = State()
    category = State()
    note = State()
    date = State()


class Change(StatesGroup):
    amount = State()
    date = State()


def card(expense: Expense, timezone: str) -> tuple[str, InlineKeyboardMarkup]:
    text = summary(expense, timezone)
    if expense.note:
        text += f"\n📝 {expense.note}"
    markup = expense_keyboard(
        expense.id,
        [("✅ Підтвердити", "confirm")],
        [("🏷 Категорія", "categories")],
        [("✏️ Сума", "amount"), ("📅 Дата", "date")],
        [("🗑 Видалити", "delete")],
    )
    return text, markup


async def _reply_card(message: Message, expense: Expense, user: User) -> None:
    text, markup = card(expense, user.timezone)
    await message.answer(text, reply_markup=markup)


async def _show(query: CallbackQuery, text: str, markup: InlineKeyboardMarkup | None) -> None:
    """Replace the message under which the button was pressed."""
    if not isinstance(query.message, Message):  # too old for Telegram to hand over
        return
    try:
        await query.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as exc:  # a second press changes nothing
        if "not modified" not in exc.message:
            raise


async def on_cancel(message: Message, state: FSMContext) -> None:
    active = await state.get_state()
    await state.clear()
    await message.answer(CANCELLED if active else NOTHING_TO_CANCEL)


# --- one message


def _moment(parsed: ParsedExpense, timezone: str) -> datetime | None:
    """When the money was spent; None for a date that cannot be."""
    now = datetime.now(ZoneInfo(timezone))
    if parsed.day is None:
        return now - timedelta(days=parsed.days_ago)
    return parse_moment(parsed.day.strftime("%d.%m.%Y"), timezone, now)


async def on_text(message: Message, session: AsyncSession, user: User) -> None:
    parsed = parse_quick_expense(message.text or "")
    spent_at = _moment(parsed, user.timezone) if parsed else None
    if parsed is None or spent_at is None:
        await message.answer(HINT)
        return
    expense = await ExpenseService(session).create(
        user,
        amount=parsed.amount,
        currency=parsed.currency,
        category_id=await Categorizer(session).choose_for_note(user.id, parsed.note),
        spent_at=spent_at,
        note=parsed.note,
        source=ExpenseSource.MANUAL_BOT,
    )
    await _reply_card(message, expense, user)


# --- /add


async def on_add(message: Message, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(Add.amount)
    await message.answer(ASK_AMOUNT)


async def on_add_amount(
    message: Message, state: FSMContext, session: AsyncSession, user: User
) -> None:
    parsed = parse_amount(message.text or "")
    if parsed is None:
        await message.answer(BAD_AMOUNT)
        return
    amount, currency = parsed
    await state.update_data(amount=str(amount), currency=currency)
    await state.set_state(Add.category)
    categories = await CategoryService(session).list(user.id)
    await message.answer(ASK_CATEGORY, reply_markup=add_categories(categories))


async def on_add_category(
    query: CallbackQuery,
    callback_data: AddStep,
    state: FSMContext,
    session: AsyncSession,
    user: User,
) -> None:
    category = await CategoryService(session).get(user.id, callback_data.value)
    await state.update_data(category_id=category.id)
    await state.set_state(Add.note)
    name = " ".join(filter(None, [category.icon, category.name]))
    await _show(query, f"{name}\n\n{ASK_NOTE}", add_choices(("Пропустити", "skip", 0)))
    await query.answer()


async def _ask_day(message: Message, state: FSMContext) -> None:
    await state.set_state(Add.date)
    markup = add_choices(("Сьогодні", "day", 0), ("Вчора", "day", 1), ("Інша дата", "other", 0))
    await message.answer(ASK_DAY, reply_markup=markup)


async def on_add_note(message: Message, state: FSMContext) -> None:
    await state.update_data(note=(message.text or "").strip())
    await _ask_day(message, state)


async def on_add_skip(query: CallbackQuery, state: FSMContext) -> None:
    if isinstance(query.message, Message):
        await query.message.edit_reply_markup(reply_markup=None)
        await _ask_day(query.message, state)
    await query.answer()


async def _save(
    state: FSMContext, session: AsyncSession, user: User, spent_at: datetime
) -> Expense:
    data = await state.get_data()
    expense = await ExpenseService(session).create(
        user,
        amount=Decimal(data["amount"]),
        currency=data["currency"],
        category_id=data["category_id"],
        spent_at=spent_at,
        note=data.get("note") or None,
        source=ExpenseSource.MANUAL_BOT,
    )
    await state.clear()
    return expense


async def on_add_day(
    query: CallbackQuery,
    callback_data: AddStep,
    state: FSMContext,
    session: AsyncSession,
    user: User,
) -> None:
    spent_at = datetime.now(ZoneInfo(user.timezone)) - timedelta(days=callback_data.value)
    expense = await _save(state, session, user, spent_at)
    await _show(query, *card(expense, user.timezone))
    await query.answer()


async def on_add_other_day(query: CallbackQuery) -> None:
    if isinstance(query.message, Message):
        await query.message.answer(ASK_DATE)
    await query.answer()


async def on_add_date(
    message: Message, state: FSMContext, session: AsyncSession, user: User
) -> None:
    now = datetime.now(ZoneInfo(user.timezone))
    spent_at = parse_moment(message.text or "", user.timezone, now)
    if spent_at is None:
        await message.answer(BAD_DATE)
        return
    await _reply_card(message, await _save(state, session, user, spent_at), user)


async def on_category_expected(message: Message) -> None:
    await message.answer("Обери категорію кнопкою вище. /cancel — скасувати.")


async def on_outdated(query: CallbackQuery) -> None:
    await query.answer(OUTDATED, show_alert=True)


# --- buttons under a saved expense


async def on_action(
    query: CallbackQuery,
    callback_data: ExpenseAction,
    state: FSMContext,
    session: AsyncSession,
    user: User,
) -> None:
    service = ExpenseService(session)
    expense_id, action = callback_data.expense_id, callback_data.action
    expense = await service.get(user.id, expense_id)  # someone else's: "not found"
    await state.clear()

    if action == "confirm":
        text, _ = card(expense, user.timezone)
        await _show(query, f"{text}\n\n✅ Підтверджено", None)
    elif action == "categories":
        categories = await CategoryService(session).list(user.id)
        if isinstance(query.message, Message):
            markup = expense_categories(expense_id, categories)
            await query.message.edit_reply_markup(reply_markup=markup)
    elif action in ("amount", "date"):
        await state.set_state(Change.amount if action == "amount" else Change.date)
        await state.update_data(expense_id=expense_id)
        if isinstance(query.message, Message):
            await query.message.answer(ASK_AMOUNT if action == "amount" else ASK_DATE)
    elif action == "delete":
        buttons = [("Так, видалити", "delete_yes"), ("Ні", "back")]
        await _show(query, "Видалити витрату?", expense_keyboard(expense_id, buttons))
    elif action == "delete_yes":
        await service.delete(user.id, expense_id)
        await _show(query, "🗑 Витрату видалено.", None)
    else:  # "category" or "back"
        if action == "category":
            expense = await service.update(
                user.id, expense_id, {"category_id": callback_data.value}
            )
        await _show(query, *card(expense, user.timezone))
    await query.answer()


async def on_new_amount(
    message: Message, state: FSMContext, session: AsyncSession, user: User
) -> None:
    parsed = parse_amount(message.text or "")
    if parsed is None:
        await message.answer(BAD_AMOUNT)
        return
    amount, currency = parsed
    expense_id = (await state.get_data())["expense_id"]
    await state.clear()
    changes = {"amount": amount} | ({"currency": currency} if currency else {})
    expense = await ExpenseService(session).update(user.id, expense_id, changes)
    await _reply_card(message, expense, user)


async def on_new_date(
    message: Message, state: FSMContext, session: AsyncSession, user: User
) -> None:
    service = ExpenseService(session)
    expense_id = (await state.get_data())["expense_id"]
    expense = await service.get(user.id, expense_id)
    spent_at = parse_moment(message.text or "", user.timezone, expense.spent_at)
    if spent_at is None:
        await message.answer(BAD_DATE)
        return
    await state.clear()
    expense = await service.update(user.id, expense_id, {"spent_at": spent_at})
    await _reply_card(message, expense, user)


def create_router() -> Router:
    router = Router(name="expenses")
    router.message.filter(F.chat.type == ChatType.PRIVATE)
    typed = F.text & ~F.text.startswith("/")

    router.message.register(on_cancel, Command("cancel"))  # leaves any dialogue
    router.message.register(on_add, Command("add"))
    router.message.register(on_add_amount, Add.amount, typed)
    router.message.register(on_category_expected, Add.category, typed)
    router.message.register(on_add_note, Add.note, typed)
    router.message.register(on_add_date, Add.date, typed)
    router.message.register(on_new_amount, Change.amount, typed)
    router.message.register(on_new_date, Change.date, typed)
    router.message.register(on_text, StateFilter(None), typed)

    query = router.callback_query
    query.register(on_action, ExpenseAction.filter())
    query.register(on_add_category, Add.category, AddStep.filter(F.step == "category"))
    query.register(on_add_skip, Add.note, AddStep.filter(F.step == "skip"))
    query.register(on_add_day, Add.date, AddStep.filter(F.step == "day"))
    query.register(on_add_other_day, Add.date, AddStep.filter(F.step == "other"))
    query.register(on_outdated, AddStep.filter())  # left over from a finished /add
    return router

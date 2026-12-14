"""/today, /week, /month, /categories and /help."""

from aiogram import F, Router
from aiogram.enums import ChatType
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import BotCommand, CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.keyboards.reports import NEW_CATEGORY, ReportPeriod, new_category, periods
from app.bot.messages import show
from app.bot.reports import report
from app.db.models import User
from app.services.analytics import AnalyticsService, Period
from app.services.categories import CategoryService

COMMANDS = [
    BotCommand(command="add", description="Додати витрату"),
    BotCommand(command="today", description="Витрати за сьогодні"),
    BotCommand(command="week", description="Витрати за тиждень"),
    BotCommand(command="month", description="Витрати за місяць"),
    BotCommand(command="categories", description="Мої категорії"),
    BotCommand(command="web", description="Увійти у веб-кабінет"),
    BotCommand(command="cancel", description="Скасувати дію"),
    BotCommand(command="help", description="Що я вмію"),
]
HELP = (
    "Я записую витрати й показую, куди йдуть гроші.\n\n"
    "📸 Надішли фото чека, скріншот або PDF.\n"
    "✍️ Напиши витрату текстом: «250 кава», «45,5$ netflix», «вчора 300 таксі».\n\n"
    + "\n".join(f"/{item.command} — {item.description.lower()}" for item in COMMANDS)
)
PERIODS = {"today": Period.DAY, "week": Period.WEEK, "month": Period.MONTH}
ASK_NAME = "Напиши назву нової категорії, можна з емодзі: «🐶 Собака». /cancel — скасувати."
BAD_NAME = "Назва має бути від 1 до 100 символів. " + ASK_NAME
MAX_NAME, MAX_ICON = 100, 16


class NewCategory(StatesGroup):
    name = State()


def split_icon(text: str) -> tuple[str | None, str]:
    """ "🐶 Собака" -> the emoji and the name; a word is never taken for an icon."""
    first, _, rest = " ".join(text.split()).partition(" ")
    if rest and len(first) <= MAX_ICON and not any(char.isalnum() for char in first):
        return first, rest
    return None, " ".join(text.split())


async def on_report(
    message: Message, command: CommandObject, session: AsyncSession, user: User
) -> None:
    period = PERIODS[command.command]
    summary = await AnalyticsService(session).summary(user, period)
    await message.answer(report(period, summary), reply_markup=periods(period))


async def on_period(
    query: CallbackQuery, callback_data: ReportPeriod, session: AsyncSession, user: User
) -> None:
    period = callback_data.period
    summary = await AnalyticsService(session).summary(user, period)
    await show(query, report(period, summary), periods(period))
    await query.answer()


async def on_categories(message: Message, session: AsyncSession, user: User) -> None:
    categories = await CategoryService(session).list(user.id)
    lines = [
        " ".join(filter(None, [category.icon, category.name]))
        + ("" if category.is_system else " (своя)")
        for category in categories
    ]
    await message.answer("🏷 Категорії:\n" + "\n".join(lines), reply_markup=new_category())


async def on_new_category(query: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(NewCategory.name)
    if isinstance(query.message, Message):
        await query.message.answer(ASK_NAME)
    await query.answer()


async def on_category_name(
    message: Message, state: FSMContext, session: AsyncSession, user: User
) -> None:
    icon, name = split_icon(message.text or "")
    if not 0 < len(name) <= MAX_NAME:
        await message.answer(BAD_NAME)
        return
    # A taken name raises: the dialogue stays open for another one
    category = await CategoryService(session).create(user.id, name=name, icon=icon, color=None)
    await state.clear()
    title = " ".join(filter(None, [category.icon, category.name]))
    await message.answer(f"✅ Додано категорію {title}")


async def on_help(message: Message) -> None:
    await message.answer(HELP)


def create_router() -> Router:
    router = Router(name="reports")
    router.message.filter(F.chat.type == ChatType.PRIVATE)
    router.message.register(on_report, Command(*PERIODS))
    router.message.register(on_categories, Command("categories"))
    router.message.register(on_help, Command("help"))
    router.message.register(on_category_name, NewCategory.name, F.text & ~F.text.startswith("/"))
    router.callback_query.register(on_period, ReportPeriod.filter())
    router.callback_query.register(on_new_category, F.data == NEW_CATEGORY)
    return router

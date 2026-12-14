from aiogram import F, Router
from aiogram.enums import ChatType
from aiogram.filters import CommandStart
from aiogram.types import Message

from app.bot.keyboards.links import link_keyboard
from app.db.models import User

GREETING = (
    "Привіт{name}! 👋\n"
    "Я Копійка — допоможу вести облік витрат.\n\n"
    "📸 Надішли мені фото чека, скріншот або PDF, і я запишу витрату.\n"
    "✍️ Або напиши її текстом: «250 кава», «вчора 300 таксі». Покроково — /add, усі команди — /help."
)


async def on_start(message: Message, user: User, frontend_url: str) -> None:
    # A deep link (`/start <payload>`) lands here too; no payload needs special handling yet
    name = f", {user.first_name}" if user.first_name else ""
    text = GREETING.format(name=name)
    keyboard = link_keyboard("Відкрити веб-кабінет", frontend_url)
    if keyboard is None:
        text += f"\n\nВеб-кабінет: {frontend_url}"
    await message.answer(text, reply_markup=keyboard)


def create_router() -> Router:
    """A new router each time: a router can be attached to only one dispatcher."""
    router = Router(name="start")
    router.message.filter(F.chat.type == ChatType.PRIVATE)
    router.message.register(on_start, CommandStart())
    return router

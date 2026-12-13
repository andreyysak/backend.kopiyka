from aiogram import F, Router
from aiogram.enums import ChatType
from aiogram.filters import Command
from aiogram.types import LinkPreviewOptions, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.keyboards.links import link_keyboard
from app.core.config import Settings
from app.db.models import User
from app.services.auth import AuthService

TEXT = (
    "🔐 Посилання для входу у веб-кабінет. Діє 5 хвилин і спрацює один раз. "
    "Нікому його не пересилай."
)


async def on_web(message: Message, user: User, session: AsyncSession, settings: Settings) -> None:
    link = await AuthService(session, settings).create_login_link(user)
    keyboard = link_keyboard("Увійти", link)
    text = TEXT if keyboard else f"{TEXT}\n\n{link}"
    # No preview: Telegram must not fetch a login link
    await message.answer(
        text, reply_markup=keyboard, link_preview_options=LinkPreviewOptions(is_disabled=True)
    )


def create_router() -> Router:
    router = Router(name="web")
    # Private chats only: in a group anyone could use the link and sign in as this user
    router.message.filter(F.chat.type == ChatType.PRIVATE)
    router.message.register(on_web, Command("web"))
    return router

from aiogram import Dispatcher
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bot.middlewares.db import DbSessionMiddleware
from app.bot.middlewares.user import UserMiddleware
from app.bot.routers import start, web
from app.bot.routers.errors import on_error
from app.core.config import Settings


def create_dispatcher(
    sessionmaker: async_sessionmaker[AsyncSession], settings: Settings
) -> Dispatcher:
    # Keyword arguments become handler parameters
    dispatcher = Dispatcher(frontend_url=settings.frontend_url, settings=settings)
    dispatcher.update.middleware(DbSessionMiddleware(sessionmaker))
    dispatcher.update.middleware(UserMiddleware())
    dispatcher.errors.register(on_error)
    dispatcher.include_router(start.create_router())
    dispatcher.include_router(web.create_router())
    return dispatcher

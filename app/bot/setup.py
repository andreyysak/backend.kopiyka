import asyncio

from aiogram import Dispatcher
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bot.albums import Albums
from app.bot.middlewares.db import DbSessionMiddleware
from app.bot.middlewares.limits import AllowListMiddleware, ThrottlingMiddleware
from app.bot.middlewares.user import UserMiddleware
from app.bot.routers import expenses, receipt_actions, receipts, reports, start, web
from app.bot.routers.errors import on_error
from app.core.config import Settings
from app.receipts.storage import LocalStorage, Storage


def create_dispatcher(
    sessionmaker: async_sessionmaker[AsyncSession],
    settings: Settings,
    *,
    files: Storage | None = None,
    queued: asyncio.Event | None = None,
) -> Dispatcher:
    # Keyword arguments become handler parameters (`storage` is taken by aiogram's FSM)
    dispatcher = Dispatcher(
        frontend_url=settings.frontend_url,
        settings=settings,
        files=files or LocalStorage(settings.storage_dir),
        queued=queued,
        albums=Albums(),
    )
    # Before the session: refused updates must cost nothing
    dispatcher.update.middleware(AllowListMiddleware(settings))
    dispatcher.update.middleware(
        ThrottlingMiddleware(settings.throttle_rate, settings.throttle_burst)
    )
    dispatcher.update.middleware(DbSessionMiddleware(sessionmaker))
    dispatcher.update.middleware(UserMiddleware())
    dispatcher.errors.register(on_error)
    dispatcher.include_router(start.create_router())
    dispatcher.include_router(web.create_router())
    dispatcher.include_router(reports.create_router())
    dispatcher.include_router(expenses.create_router())
    dispatcher.include_router(receipts.create_router())
    dispatcher.include_router(receipt_actions.create_router())
    return dispatcher

"""FastAPI factory. One process runs the API, the bot and the receipt worker."""

import asyncio
import contextlib
from collections.abc import AsyncIterator
from datetime import timedelta

import httpx
import structlog
from aiogram import Bot, Dispatcher
from aiogram.exceptions import TelegramAPIError
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.routing import APIRoute

from app.api import health, webhook
from app.api.errors import register_error_handlers
from app.api.middleware import RequestContextMiddleware
from app.api.v1.router import api_router
from app.bot.budget_alerter import BudgetAlerter
from app.bot.failure_alerter import FailureAlerter
from app.bot.notifier import BotNotifier
from app.bot.routers.reports import COMMANDS
from app.bot.setup import create_dispatcher
from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.core.monitoring import setup_sentry
from app.db.engine import create_engine
from app.db.session import create_sessionmaker
from app.monobank.client import MonobankClient
from app.monobank.sync import MonobankSync
from app.rates.nbu import NbuClient
from app.rates.sync import RateSync
from app.receipts.extractors.ocr import OcrExtractor
from app.receipts.extractors.qr import QrExtractor
from app.receipts.pipeline import RecognitionPipeline
from app.receipts.storage import LocalStorage
from app.receipts.worker import ReceiptWorker

logger = structlog.get_logger(__name__)


def _log_polling_exit(task: asyncio.Task[None]) -> None:
    if not task.cancelled() and (error := task.exception()):
        logger.error("bot_polling_crashed", exc_info=error)


async def _stop_polling(dispatcher: Dispatcher, task: asyncio.Task[None]) -> None:
    if not task.done():
        try:
            await dispatcher.stop_polling()
        except RuntimeError:  # the task has not started polling yet
            task.cancel()
    # A crash is already logged by the done callback
    with contextlib.suppress(asyncio.CancelledError, Exception):
        await task


async def _set_commands(bot: Bot) -> None:
    try:
        await bot.set_my_commands(COMMANDS)
    except TelegramAPIError:  # only the menu: not worth refusing to start
        logger.warning("bot_commands_not_set", exc_info=True)


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings
    engine = create_engine(settings.database_url)
    sessionmaker = create_sessionmaker(engine)
    bot = Bot(settings.bot_token.get_secret_value())
    storage = LocalStorage(settings.storage_dir)
    pipeline = RecognitionPipeline(
        [QrExtractor(), OcrExtractor(settings.ocr_languages, settings.tesseract_cmd)]
    )
    worker = ReceiptWorker(
        sessionmaker, storage, pipeline, concurrency=settings.receipt_worker_concurrency
    )
    dispatcher = create_dispatcher(sessionmaker, settings, files=storage, queued=worker.wake)
    worker.notifier = BotNotifier(bot, sessionmaker)
    app.state.storage = storage
    app.state.worker = worker
    app.state.engine = engine
    app.state.sessionmaker = sessionmaker
    app.state.bot = bot
    app.state.dispatcher = dispatcher

    polling: asyncio.Task[None] | None = None
    bank_sync: asyncio.Task[None] | None = None
    alerts: asyncio.Task[None] | None = None
    rates: asyncio.Task[None] | None = None
    failures: asyncio.Task[None] | None = None
    bank_http = httpx.AsyncClient(timeout=30)
    try:
        if settings.bot_mode == "polling":
            # Signals belong to uvicorn; the bot session is closed below
            polling = asyncio.create_task(
                dispatcher.start_polling(bot, handle_signals=False, close_bot_session=False)
            )
            polling.add_done_callback(_log_polling_exit)
        else:
            assert settings.webhook_base_url and settings.webhook_secret
            await bot.set_webhook(
                settings.webhook_base_url.rstrip("/") + webhook.WEBHOOK_PATH,
                secret_token=settings.webhook_secret.get_secret_value(),
                allowed_updates=dispatcher.resolve_used_update_types(),
            )
        await _set_commands(bot)
        worker.start()
        alerter = BudgetAlerter(sessionmaker, bot, settings)
        alerts = asyncio.create_task(alerter.run_forever())
        if settings.admin_telegram_id is not None:
            failures = asyncio.create_task(
                FailureAlerter(sessionmaker, bot, settings).run_forever()
            )
        rate_sync = RateSync(
            sessionmaker, NbuClient(bank_http), interval=timedelta(hours=settings.rates_sync_hours)
        )
        rates = asyncio.create_task(rate_sync.run_forever())
        if settings.monobank_token and settings.monobank_telegram_id:
            sync = MonobankSync(
                sessionmaker,
                MonobankClient(settings.monobank_token, bank_http),
                owner_telegram_id=settings.monobank_telegram_id,
                interval=timedelta(minutes=settings.monobank_sync_minutes),
            )
            bank_sync = asyncio.create_task(sync.run_forever())
        yield
    finally:
        if bank_sync:  # it mostly sleeps between rate-limited calls
            bank_sync.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await bank_sync
        if failures:
            failures.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await failures
        if rates:
            rates.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await rates
        await bank_http.aclose()
        if alerts:
            alerts.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await alerts
        await worker.stop()
        if polling:
            await _stop_polling(dispatcher, polling)
        await bot.session.close()
        await engine.dispose()


def _operation_id(route: APIRoute) -> str:
    """Stable ids `{tag}_{name}`: the Angular client is generated from them."""
    return f"{route.tags[0]}_{route.name}" if route.tags else route.name


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.env)
    setup_sentry(settings)

    app = FastAPI(
        title="Kopiyka API",
        lifespan=lifespan,
        generate_unique_id_function=_operation_id,
    )
    app.state.settings = settings

    # The last middleware added is the outermost: CORS also covers 500 responses
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-ID"],
    )
    register_error_handlers(app)

    app.include_router(health.router)
    app.include_router(api_router)
    if settings.bot_mode == "webhook":
        app.include_router(webhook.router)
    return app


app = create_app()

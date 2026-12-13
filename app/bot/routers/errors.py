"""Log handler failures and tell the user something went wrong."""

import structlog
from aiogram.types import ErrorEvent

from app.core.exceptions import AppError

logger = structlog.get_logger(__name__)

GENERIC_MESSAGE = "😔 Щось пішло не так. Спробуй ще раз трохи пізніше."


async def on_error(event: ErrorEvent) -> None:
    exception = event.exception
    if isinstance(exception, AppError):
        text = exception.message
        logger.info("bot_domain_error", code=exception.code)
    else:
        text = GENERIC_MESSAGE
        logger.error("bot_handler_error", exc_info=exception)

    if event.update.message:
        await event.update.message.answer(text, parse_mode=None)
    elif event.update.callback_query:
        await event.update.callback_query.answer(text[:200], show_alert=True)

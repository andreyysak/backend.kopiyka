import hmac

from aiogram.types import Update
from fastapi import APIRouter, Request, Response

from app.core.exceptions import PermissionDeniedError

WEBHOOK_PATH = "/bot/webhook"

router = APIRouter()


@router.post(WEBHOOK_PATH, include_in_schema=False)
async def telegram_webhook(request: Request) -> Response:
    expected = request.app.state.settings.webhook_secret.get_secret_value()
    received = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
    if not hmac.compare_digest(received.encode(), expected.encode()):
        raise PermissionDeniedError(code="invalid_webhook_secret")

    bot = request.app.state.bot
    update = Update.model_validate(await request.json(), context={"bot": bot})
    await request.app.state.dispatcher.feed_update(bot, update)
    return Response(status_code=200)

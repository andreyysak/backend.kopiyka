"""Tell the admin when recognition fails again and again: that is the service, not one photo."""

import asyncio
from collections import Counter

import structlog
from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.db.models import ReceiptStatus
from app.repositories.receipts import ReceiptRepository

logger = structlog.get_logger(__name__)


def message(streak: int, codes: list[str | None]) -> str:
    reasons = ", ".join(f"{code or '?'} ×{n}" for code, n in Counter(codes).most_common())
    return (
        f"🚨 Розпізнавання чеків: {streak} невдач поспіль ({reasons}). "
        "Перевір логи, Tesseract і місце на диску."
    )


class FailureAlerter:
    def __init__(
        self, sessionmaker: async_sessionmaker[AsyncSession], bot: Bot, settings: Settings
    ) -> None:
        self.sessionmaker = sessionmaker
        self.bot = bot
        self.settings = settings
        self.alerted = False  # one message per streak, not one per check

    async def run_forever(self) -> None:
        while True:
            await asyncio.sleep(self.settings.failure_check_seconds)
            try:
                await self.check_once()
            except Exception:
                logger.exception("failure_check_failed")

    async def check_once(self) -> bool:
        """True if the admin was told just now."""
        if self.settings.admin_telegram_id is None:
            return False
        streak = self.settings.failure_alert_streak
        async with self.sessionmaker() as session:
            latest = await ReceiptRepository(session).recent_outcomes(streak)
        failing = len(latest) == streak and all(s is ReceiptStatus.FAILED for _, s, _ in latest)
        if not failing:
            self.alerted = False  # a success ends the streak: the next one is news again
            return False
        if self.alerted:
            return False
        try:
            await self.bot.send_message(
                self.settings.admin_telegram_id, message(streak, [code for _, _, code in latest])
            )
        except TelegramAPIError:
            logger.warning("failure_alert_undeliverable", exc_info=True)
            return False  # try again next time: the admin may have just started the bot
        self.alerted = True
        return True

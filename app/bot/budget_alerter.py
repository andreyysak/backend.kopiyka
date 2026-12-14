"""Warn in Telegram when spending passes 80% or 100% of a budget.

A periodic check rather than a hook on every change: expenses come from the bot, the web,
receipts and the bank, and this way none of them can be missed.
"""

import asyncio

import structlog
from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bot.formatting import money
from app.core.config import Settings
from app.db.models import User
from app.repositories.budgets import BudgetRepository
from app.services.budget_alerts import EXCEEDED, BudgetAlertService, DueAlert
from app.services.categories import CategoryService

logger = structlog.get_logger(__name__)


def message(alert: DueAlert, name: str) -> str:
    item = alert.progress
    spent = money(item.spent, item.budget.currency)
    limit = money(item.budget.amount, item.budget.currency)
    percent = f"{round(item.spent / item.budget.amount * 100)}%"
    if alert.thresholds[-1] == EXCEEDED:
        return f"🚨 Бюджет «{name}» перевищено: {spent} із {limit} ({percent})."
    return f"⚠️ Бюджет «{name}»: витрачено {spent} із {limit} ({percent})."


class BudgetAlerter:
    def __init__(
        self, sessionmaker: async_sessionmaker[AsyncSession], bot: Bot, settings: Settings
    ) -> None:
        self.sessionmaker = sessionmaker
        self.bot = bot
        self.settings = settings

    async def run_forever(self) -> None:
        while True:
            await asyncio.sleep(self.settings.budget_check_seconds)
            try:
                await self.check_once()
            except Exception:
                logger.exception("budget_check_failed")

    async def check_once(self) -> int:
        """Return the number of warnings sent."""
        async with self.sessionmaker() as session:
            users = await BudgetRepository(session).users_with_budgets()
        sent = 0
        for user in users:
            if not self.settings.is_allowed(user.telegram_id):
                continue
            try:  # one person's failure must not silence the others
                sent += await self._check(user)
            except Exception:
                logger.exception("budget_alert_failed", user_id=user.id)
        return sent

    async def _check(self, user: User) -> int:
        async with self.sessionmaker() as session:
            due = await BudgetAlertService(session).due(user)
        sent = 0
        for alert in due:
            async with self.sessionmaker.begin() as session:
                if not await BudgetAlertService(session).claim(alert):
                    continue
                name = await self._name(session, user, alert)
                try:
                    await self.bot.send_message(user.telegram_id, message(alert, name))
                    sent += 1
                except (TelegramForbiddenError, TelegramBadRequest):
                    # Blocked or no chat: repeating every half a minute would not help
                    logger.warning("budget_alert_undeliverable", user_id=user.id, exc_info=True)
        return sent

    async def _name(self, session: AsyncSession, user: User, alert: DueAlert) -> str:
        category_id = alert.progress.budget.category_id
        if category_id is None:
            return "Загальний"
        category = await CategoryService(session).get(user.id, category_id)
        return " ".join(filter(None, [category.icon, category.name]))

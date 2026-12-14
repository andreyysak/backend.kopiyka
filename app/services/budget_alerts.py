"""Which budget warnings are due. Sending them is the bot's job."""

from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User
from app.repositories.budgets import BudgetRepository
from app.services.budgets import WARNING_THRESHOLD, BudgetProgress, BudgetService, BudgetStatus

WARNING, EXCEEDED = 80, 100


@dataclass(frozen=True, slots=True)
class DueAlert:
    progress: BudgetProgress
    month: date
    thresholds: tuple[int, ...]  # all that are crossed, the highest last


def crossed(progress: BudgetProgress) -> tuple[int, ...]:
    if progress.status is BudgetStatus.EXCEEDED:
        return WARNING, EXCEEDED
    if progress.spent >= progress.budget.amount * WARNING_THRESHOLD:
        return (WARNING,)
    return ()


class BudgetAlertService:
    def __init__(self, session: AsyncSession) -> None:
        self.budgets = BudgetRepository(session)
        self.progress = BudgetService(session)

    async def due(self, user: User, today: date | None = None) -> list[DueAlert]:
        """Budgets past a threshold this month; `claim` says whether it was told already."""
        today = today or datetime.now(ZoneInfo(user.timezone)).date()
        month = today.replace(day=1)
        return [
            DueAlert(item, month, thresholds)
            for item in await self.progress.get_budget_progress(user, month)
            if (thresholds := crossed(item))
        ]

    async def claim(self, alert: DueAlert) -> bool:
        """Record the thresholds; True if the highest of them is new and worth a message.

        Commit only after the message is sent, so a failed one is tried again.
        """
        new = [
            await self.budgets.mark_alert(alert.progress.budget.id, alert.month, threshold)
            for threshold in alert.thresholds
        ]
        return new[-1]

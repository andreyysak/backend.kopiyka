from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Budget, User
from app.repositories.budgets import BudgetRepository

WARNING_THRESHOLD = Decimal("0.8")


class BudgetStatus(StrEnum):
    OK = "ok"  # below 80%
    WARNING = "warning"  # 80-100%
    EXCEEDED = "exceeded"  # above 100%


@dataclass(frozen=True, slots=True)
class BudgetProgress:
    budget: Budget
    spent: Decimal
    remaining: Decimal  # negative once exceeded
    progress: Decimal  # share of the limit, 0.82 = 82%
    status: BudgetStatus


def month_bounds(month: date, timezone: str) -> tuple[datetime, datetime]:
    """[start, end) of the calendar month as the user sees it."""
    zone = ZoneInfo(timezone)
    first = month.replace(day=1)
    following = date(first.year + first.month // 12, first.month % 12 + 1, 1)
    return (
        datetime.combine(first, time.min, zone),
        datetime.combine(following, time.min, zone),
    )


class BudgetService:
    def __init__(self, session: AsyncSession) -> None:
        self.budgets = BudgetRepository(session)

    async def get_budget_progress(self, user: User, month: date) -> Sequence[BudgetProgress]:
        """Progress of every active budget. Only expenses in the budget's currency count."""
        budgets = await self.budgets.list_active(user.id)
        start, end = month_bounds(month, user.timezone)
        sums = {
            currency: await self.budgets.spent_by_category(user.id, currency, start, end)
            for currency in {budget.currency for budget in budgets}
        }

        result = []
        for budget in budgets:
            by_category = sums[budget.currency]
            spent = (
                sum(by_category.values(), Decimal("0.00"))
                if budget.category_id is None
                else by_category.get(budget.category_id, Decimal("0.00"))
            )
            ratio = spent / budget.amount
            if ratio > 1:
                status = BudgetStatus.EXCEEDED
            elif ratio >= WARNING_THRESHOLD:
                status = BudgetStatus.WARNING
            else:
                status = BudgetStatus.OK
            result.append(
                BudgetProgress(
                    budget=budget,
                    spent=spent,
                    remaining=budget.amount - spent,
                    progress=ratio.quantize(Decimal("0.01"), ROUND_HALF_UP),
                    status=status,
                )
            )
        return result

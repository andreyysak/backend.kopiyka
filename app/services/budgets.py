from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.db.models import Budget, User
from app.repositories.budgets import BudgetRepository
from app.services.categories import CategoryService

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
        self.categories = CategoryService(session)

    async def list(self, user_id: int) -> Sequence[Budget]:
        return await self.budgets.list_for_user(user_id)

    async def get(self, user_id: int, budget_id: int) -> Budget:
        """Someone else's budget does not exist for this user."""
        budget = await self.budgets.get_for_user(budget_id, user_id)
        if budget is None:
            raise NotFoundError("Бюджет не знайдено", code="budget_not_found")
        return budget

    async def create(
        self, user: User, *, amount: Decimal, category_id: int | None, currency: str | None
    ) -> Budget:
        if category_id is not None:
            category = await self.categories.get(user.id, category_id)
            if category.is_archived:
                raise ValidationError("Категорія в архіві", code="category_archived")
        budget = Budget(
            user_id=user.id,
            category_id=category_id,
            amount=amount,
            currency=currency or user.default_currency,
        )
        try:
            async with self.budgets.session.begin_nested():
                await self.budgets.add(budget)
        except IntegrityError as exc:  # one per category, and one overall
            raise ConflictError("Такий бюджет уже є", code="budget_exists") from exc
        await self.budgets.session.refresh(budget)  # the amount as stored: 500 is "500.00"
        return budget

    async def update(self, user_id: int, budget_id: int, changes: Mapping[str, Any]) -> Budget:
        budget = await self.get(user_id, budget_id)
        for field, value in changes.items():
            setattr(budget, field, value)
        await self.budgets.session.flush()
        await self.budgets.session.refresh(budget)
        return budget

    async def delete(self, user_id: int, budget_id: int) -> None:
        await self.budgets.delete(await self.get(user_id, budget_id))

    async def get_budget_progress(self, user: User, month: date) -> Sequence[BudgetProgress]:
        """Progress of every active budget.

        A budget in the user's base currency counts everything, converted at the rate of the day;
        one in another currency counts only the expenses in that currency.
        """
        budgets = await self.budgets.list_active(user.id)
        start, end = month_bounds(month, user.timezone)
        sums = {
            currency: await self.budgets.spent_by_category(
                user.id, currency, start, end, base=currency == user.default_currency
            )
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

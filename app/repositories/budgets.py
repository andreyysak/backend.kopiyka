from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from app.db.models import Budget, BudgetAlert, Expense, User
from app.repositories.base import BaseRepository


class BudgetRepository(BaseRepository[Budget]):
    model = Budget

    async def list_active(self, user_id: int) -> Sequence[Budget]:
        query = (
            select(Budget)
            .where(Budget.user_id == user_id, Budget.is_active.is_(True))
            .order_by(Budget.category_id.nulls_first())
        )
        return (await self.session.scalars(query)).all()

    async def spent_by_category(
        self, user_id: int, currency: str, start: datetime, end: datetime, *, base: bool
    ) -> dict[int | None, Decimal]:
        """Sums of the user's expenses in [start, end), keyed by category.

        `base`: the budget is in the user's base currency, so every expense counts, converted.
        Otherwise only expenses in the budget's own currency do.
        """
        amount = Expense.amount_base if base else Expense.amount
        query = (
            select(Expense.category_id, func.coalesce(func.sum(amount), 0))
            .where(
                Expense.user_id == user_id,
                Expense.deleted_at.is_(None),
                Expense.spent_at >= start,
                Expense.spent_at < end,
                amount.is_not(None) if base else Expense.currency == currency,
            )
            .group_by(Expense.category_id)
        )
        return {category_id: total for category_id, total in await self.session.execute(query)}

    async def list_for_user(self, user_id: int) -> Sequence[Budget]:
        """Switched off ones too; the overall budget first."""
        query = (
            select(Budget)
            .where(Budget.user_id == user_id)
            .order_by(Budget.category_id.nulls_first(), Budget.id)
        )
        return (await self.session.scalars(query)).all()

    async def get_for_user(self, budget_id: int, user_id: int) -> Budget | None:
        query = select(Budget).where(Budget.id == budget_id, Budget.user_id == user_id)
        return await self.session.scalar(query)

    async def users_with_budgets(self) -> Sequence[User]:
        """Active people who have at least one active budget."""
        with_budget = select(Budget.user_id).where(Budget.is_active.is_(True))
        query = select(User).where(User.is_active.is_(True), User.id.in_(with_budget))
        return (await self.session.scalars(query.order_by(User.id))).all()

    async def mark_alert(self, budget_id: int, month: date, threshold: int) -> bool:
        """False if this warning was already recorded."""
        statement = (
            insert(BudgetAlert)
            .values(budget_id=budget_id, month=month, threshold=threshold)
            .on_conflict_do_nothing(index_elements=["budget_id", "month", "threshold"])
            .returning(BudgetAlert.id)
        )
        return await self.session.scalar(statement) is not None

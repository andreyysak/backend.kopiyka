from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal

from sqlalchemy import func, select

from app.db.models import Budget, Expense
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
        self, user_id: int, currency: str, start: datetime, end: datetime
    ) -> dict[int | None, Decimal]:
        """Sums of the user's expenses in [start, end), keyed by category."""
        query = (
            select(Expense.category_id, func.sum(Expense.amount))
            .where(
                Expense.user_id == user_id,
                Expense.currency == currency,
                Expense.deleted_at.is_(None),
                Expense.spent_at >= start,
                Expense.spent_at < end,
            )
            .group_by(Expense.category_id)
        )
        return {category_id: total for category_id, total in await self.session.execute(query)}

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import ColumnElement, UnaryExpression, func, or_, select
from sqlalchemy.orm import selectinload

from app.db.models import Expense, ExpenseSource, Receipt
from app.repositories.base import BaseRepository


class ExpenseSort(StrEnum):
    SPENT_AT_DESC = "-spent_at"
    SPENT_AT_ASC = "spent_at"
    AMOUNT_DESC = "-amount"
    AMOUNT_ASC = "amount"


@dataclass(frozen=True, slots=True)
class ExpenseFilters:
    date_from: datetime | None = None  # inclusive
    date_to: datetime | None = None  # exclusive
    category_ids: Sequence[int] = ()
    min_amount: Decimal | None = None
    max_amount: Decimal | None = None
    source: ExpenseSource | None = None
    q: str | None = None  # substring of merchant or note


_ORDER: dict[ExpenseSort, UnaryExpression[Any]] = {
    ExpenseSort.SPENT_AT_DESC: Expense.spent_at.desc(),
    ExpenseSort.SPENT_AT_ASC: Expense.spent_at.asc(),
    ExpenseSort.AMOUNT_DESC: Expense.amount.desc(),
    ExpenseSort.AMOUNT_ASC: Expense.amount.asc(),
}


def _conditions(user_id: int, filters: ExpenseFilters) -> list[ColumnElement[bool]]:
    conditions = [Expense.user_id == user_id, Expense.deleted_at.is_(None)]
    if filters.date_from is not None:
        conditions.append(Expense.spent_at >= filters.date_from)
    if filters.date_to is not None:
        conditions.append(Expense.spent_at < filters.date_to)
    if filters.category_ids:
        conditions.append(Expense.category_id.in_(filters.category_ids))
    if filters.min_amount is not None:
        conditions.append(Expense.amount >= filters.min_amount)
    if filters.max_amount is not None:
        conditions.append(Expense.amount <= filters.max_amount)
    if filters.source is not None:
        conditions.append(Expense.source == filters.source)
    if filters.q:
        conditions.append(
            or_(
                Expense.merchant.icontains(filters.q, autoescape=True),
                Expense.note.icontains(filters.q, autoescape=True),
            )
        )
    return conditions


class ExpenseRepository(BaseRepository[Expense]):
    model = Expense

    async def get_for_user(self, expense_id: int, user_id: int) -> Expense | None:
        """With category, receipt and its items loaded. Soft-deleted ones are hidden."""
        query = (
            select(Expense)
            .where(Expense.id == expense_id, Expense.user_id == user_id)
            .where(Expense.deleted_at.is_(None))
            .options(
                selectinload(Expense.category),
                selectinload(Expense.receipt).selectinload(Receipt.items),
            )
            .execution_options(populate_existing=True)
        )
        return await self.session.scalar(query)

    async def list_all(
        self, user_id: int, filters: ExpenseFilters, *, sort: ExpenseSort
    ) -> Sequence[Expense]:
        """Every match with its category, for export."""
        query = (
            select(Expense)
            .where(*_conditions(user_id, filters))
            .options(selectinload(Expense.category))
            .order_by(_ORDER[sort], Expense.id.desc())
        )
        return (await self.session.scalars(query)).all()

    async def search(
        self,
        user_id: int,
        filters: ExpenseFilters | None = None,
        *,
        sort: ExpenseSort = ExpenseSort.SPENT_AT_DESC,
        page: int = 1,
        size: int = 20,
    ) -> tuple[Sequence[Expense], int]:
        """One page of the user's expenses and the total number of matches."""
        conditions = _conditions(user_id, filters or ExpenseFilters())
        total = await self.session.scalar(
            select(func.count()).select_from(Expense).where(*conditions)
        )
        query = (
            select(Expense)
            .where(*conditions)
            .options(selectinload(Expense.category))
            .order_by(_ORDER[sort], Expense.id.desc())  # id keeps pages stable on ties
            .limit(size)
            .offset((page - 1) * size)
            .execution_options(populate_existing=True)
        )
        return (await self.session.scalars(query)).all(), total or 0

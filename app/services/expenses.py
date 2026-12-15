from collections.abc import Mapping, Sequence
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import NotFoundError, ValidationError
from app.db.models import Expense, ExpenseSource, User
from app.repositories.expenses import ExpenseFilters, ExpenseRepository, ExpenseSort
from app.services.categories import CategoryService
from app.services.categorizer import Categorizer
from app.services.currency import CurrencyService


class ExpenseService:
    def __init__(self, session: AsyncSession) -> None:
        self.expenses = ExpenseRepository(session)
        self.categories = CategoryService(session)
        self.categorizer = Categorizer(session)
        self.currency = CurrencyService(session)

    async def search(
        self,
        user_id: int,
        filters: ExpenseFilters,
        *,
        sort: ExpenseSort,
        page: int,
        size: int,
    ) -> tuple[Sequence[Expense], int]:
        return await self.expenses.search(user_id, filters, sort=sort, page=page, size=size)

    async def list_all(
        self, user_id: int, filters: ExpenseFilters, *, sort: ExpenseSort
    ) -> Sequence[Expense]:
        return await self.expenses.list_all(user_id, filters, sort=sort)

    async def get(self, user_id: int, expense_id: int) -> Expense:
        """With category and receipt. Someone else's expense does not exist for this user."""
        expense = await self.expenses.get_for_user(expense_id, user_id)
        if expense is None:
            raise NotFoundError("Витрату не знайдено", code="expense_not_found")
        return expense

    async def create(
        self,
        user: User,
        *,
        amount: Decimal,
        currency: str | None = None,
        category_id: int | None = None,
        spent_at: datetime | None = None,
        merchant: str | None = None,
        note: str | None = None,
        source: ExpenseSource = ExpenseSource.MANUAL_WEB,
    ) -> Expense:
        if category_id is not None:
            await self._check_category(user.id, category_id)
        expense = Expense(
            user_id=user.id,
            amount=amount,
            currency=currency or user.default_currency,
            category_id=category_id,
            merchant=merchant,
            note=note,
            source=source,
        )
        if spent_at is not None:  # otherwise the database default: now
            expense.spent_at = spent_at
        await self.currency.apply(expense, user)
        await self.expenses.add(expense)
        return await self.get(user.id, expense.id)

    async def update(self, user_id: int, expense_id: int, changes: Mapping[str, Any]) -> Expense:
        expense = await self.get(user_id, expense_id)
        category_id = changes.get("category_id")
        # An expense may keep its archived category, but cannot be moved into one
        # None unless the expense is being moved into another category
        new_category = category_id if category_id != expense.category_id else None
        if new_category is not None:
            await self._check_category(user_id, new_category)
        for field, value in changes.items():
            setattr(expense, field, value)
        if changes.keys() & {"amount", "currency", "spent_at"}:
            user = await self.expenses.session.get_one(User, user_id)
            await self.currency.apply(expense, user)
        if new_category is not None:
            await self.categorizer.remember(user_id, expense.merchant or expense.note, new_category)
        await self.expenses.session.flush()
        return await self.get(user_id, expense_id)  # reload the category

    async def delete(self, user_id: int, expense_id: int) -> None:
        """Soft delete."""
        expense = await self.get(user_id, expense_id)
        expense.deleted_at = func.now()
        await self.expenses.session.flush()

    async def _check_category(self, user_id: int, category_id: int) -> None:
        category = await self.categories.get(user_id, category_id)
        if category.is_archived:
            raise ValidationError("Категорія в архіві", code="category_archived")

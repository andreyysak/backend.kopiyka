from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, NotFoundError, PermissionDeniedError
from app.db.models import Category
from app.repositories.categories import CategoryRepository


def _name_taken() -> ConflictError:
    return ConflictError("Категорія з такою назвою вже існує", code="category_name_taken")


class CategoryService:
    def __init__(self, session: AsyncSession) -> None:
        self.categories = CategoryRepository(session)

    async def list(self, user_id: int, *, include_archived: bool = False) -> Sequence[Category]:
        return await self.categories.list_for_user(user_id, include_archived=include_archived)

    async def get(self, user_id: int, category_id: int) -> Category:
        """A system or own category. Someone else's one does not exist for this user."""
        category = await self.categories.get_for_user(category_id, user_id)
        if category is None:
            raise NotFoundError("Категорію не знайдено", code="category_not_found")
        return category

    async def create(
        self, user_id: int, *, name: str, icon: str | None, color: str | None
    ) -> Category:
        await self._ensure_name_is_free(user_id, name)
        category = Category(user_id=user_id, name=name, icon=icon, color=color)
        try:
            async with self.categories.session.begin_nested():
                return await self.categories.add(category)
        except IntegrityError as exc:  # a concurrent request took the name
            raise _name_taken() from exc

    async def update(self, user_id: int, category_id: int, changes: Mapping[str, Any]) -> Category:
        category = await self._get_own(user_id, category_id)
        if "name" in changes:
            await self._ensure_name_is_free(user_id, changes["name"], ignore_id=category.id)
        try:
            async with self.categories.session.begin_nested():
                for field, value in changes.items():
                    setattr(category, field, value)
        except IntegrityError as exc:
            raise _name_taken() from exc
        return category

    async def delete(self, user_id: int, category_id: int) -> None:
        """Archive a category that has expenses, so history keeps it; otherwise remove it."""
        category = await self._get_own(user_id, category_id)
        if await self.categories.has_expenses(category.id):
            category.is_archived = True
            await self.categories.session.flush()
        else:
            await self.categories.delete(category)

    async def _get_own(self, user_id: int, category_id: int) -> Category:
        category = await self.get(user_id, category_id)
        if category.is_system:
            raise PermissionDeniedError(
                "Системні категорії не можна змінювати", code="system_category"
            )
        return category

    async def _ensure_name_is_free(
        self, user_id: int, name: str, *, ignore_id: int | None = None
    ) -> None:
        # Case-insensitive and including system ones: two "Продукти" in one list would confuse
        visible = await self.categories.list_for_user(user_id, include_archived=True)
        if any(c.id != ignore_id and c.name.casefold() == name.casefold() for c in visible):
            raise _name_taken()

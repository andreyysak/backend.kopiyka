from collections.abc import Sequence

from sqlalchemy import exists, or_, select
from sqlalchemy.dialects.postgresql import insert

from app.db.models import Category, Expense
from app.repositories.base import BaseRepository


class CategoryRepository(BaseRepository[Category]):
    model = Category

    async def list_for_user(
        self, user_id: int, *, include_archived: bool = False
    ) -> Sequence[Category]:
        """System categories plus the user's own."""
        query = select(Category).where(or_(Category.user_id.is_(None), Category.user_id == user_id))
        if not include_archived:
            query = query.where(Category.is_archived.is_(False))
        return (await self.session.scalars(query.order_by(Category.id))).all()

    async def get_for_user(self, category_id: int, user_id: int) -> Category | None:
        query = select(Category).where(
            Category.id == category_id,
            or_(Category.user_id.is_(None), Category.user_id == user_id),
        )
        return await self.session.scalar(query)

    async def has_expenses(self, category_id: int) -> bool:
        """Soft-deleted expenses count too: they still point at the category."""
        query = select(exists().where(Expense.category_id == category_id))
        return bool(await self.session.scalar(query))

    async def add_system(self, categories: Sequence[dict[str, str]]) -> int:
        """Insert missing system categories; return how many were added."""
        statement = (
            insert(Category)
            .values([{"user_id": None, **category} for category in categories])
            .on_conflict_do_nothing(index_elements=[Category.user_id, Category.name])
            .returning(Category.id)
        )
        return len((await self.session.scalars(statement)).all())

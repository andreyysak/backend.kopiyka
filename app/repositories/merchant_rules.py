from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from app.db.models import Category, MerchantRule
from app.repositories.base import BaseRepository


class MerchantRuleRepository(BaseRepository[MerchantRule]):
    model = MerchantRule

    async def category_for(self, user_id: int, merchant_key: str) -> int | None:
        """The chosen category, unless it has been archived since."""
        query = (
            select(MerchantRule.category_id)
            .join(Category, Category.id == MerchantRule.category_id)
            .where(MerchantRule.user_id == user_id, MerchantRule.merchant_key == merchant_key)
            .where(Category.is_archived.is_(False))
        )
        return await self.session.scalar(query)

    async def remember(self, user_id: int, merchant_key: str, category_id: int) -> None:
        statement = insert(MerchantRule).values(
            user_id=user_id, merchant_key=merchant_key, category_id=category_id
        )
        await self.session.execute(
            statement.on_conflict_do_update(
                index_elements=["user_id", "merchant_key"],
                set_={"category_id": category_id, "updated_at": func.now()},
            )
        )

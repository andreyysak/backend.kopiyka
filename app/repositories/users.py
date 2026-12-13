from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from app.db.models import User
from app.repositories.base import BaseRepository


class UserRepository(BaseRepository[User]):
    model = User

    async def get_by_telegram_id(self, telegram_id: int) -> User | None:
        return await self.session.scalar(select(User).where(User.telegram_id == telegram_id))

    async def upsert_from_telegram(
        self,
        telegram_id: int,
        *,
        username: str | None = None,
        first_name: str | None = None,
        last_name: str | None = None,
        language_code: str | None = None,
    ) -> User:
        """Atomic: two concurrent updates from a new user cannot create duplicates."""
        profile = {
            "username": username,
            "first_name": first_name,
            "last_name": last_name,
            # The web login widget sends no language: keep the known one
            **({"language_code": language_code} if language_code else {}),
        }
        statement = (
            insert(User)
            .values(telegram_id=telegram_id, **profile)
            .on_conflict_do_update(
                index_elements=[User.telegram_id], set_={**profile, "updated_at": func.now()}
            )
            .returning(User)
        )
        result = await self.session.scalars(
            statement, execution_options={"populate_existing": True}
        )
        return result.one()

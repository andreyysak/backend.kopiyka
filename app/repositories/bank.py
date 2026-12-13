from collections.abc import Collection
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.db.models import BankAccountCursor, BankTransaction
from app.repositories.base import BaseRepository


class BankRepository(BaseRepository[BankTransaction]):
    model = BankTransaction

    async def by_external_ids(
        self, user_id: int, external_ids: Collection[str]
    ) -> dict[str, BankTransaction]:
        query = select(BankTransaction).where(
            BankTransaction.user_id == user_id, BankTransaction.external_id.in_(external_ids)
        )
        return {row.external_id: row for row in await self.session.scalars(query)}

    async def cursors(self, user_id: int) -> dict[str, datetime]:
        query = select(BankAccountCursor).where(BankAccountCursor.user_id == user_id)
        return {row.account_id: row.synced_to for row in await self.session.scalars(query)}

    async def save_cursor(self, user_id: int, account_id: str, synced_to: datetime) -> None:
        statement = insert(BankAccountCursor).values(
            user_id=user_id, account_id=account_id, synced_to=synced_to
        )
        await self.session.execute(
            statement.on_conflict_do_update(
                index_elements=["user_id", "account_id"], set_={"synced_to": synced_to}
            )
        )

from datetime import timedelta

from sqlalchemy import case, func, literal, or_, select, update
from sqlalchemy.orm import selectinload

from app.db.models import Receipt, ReceiptStatus
from app.repositories.base import BaseRepository


class ReceiptRepository(BaseRepository[Receipt]):
    model = Receipt

    async def get_for_user(self, receipt_id: int, user_id: int) -> Receipt | None:
        query = (
            select(Receipt)
            .where(Receipt.id == receipt_id, Receipt.user_id == user_id)
            .options(selectinload(Receipt.items))
        )
        return await self.session.scalar(query)

    async def get_by_sha256(self, user_id: int, sha256: str) -> Receipt | None:
        query = select(Receipt).where(Receipt.user_id == user_id, Receipt.sha256 == sha256)
        return await self.session.scalar(query)

    async def claim_next_pending(self) -> Receipt | None:
        """Move the oldest pending receipt to `processing`.

        SKIP LOCKED: concurrent workers never get the same row. Commit right away,
        so that the row lock is not held while the receipt is being recognised.
        """
        oldest = (
            select(Receipt.id)
            .where(Receipt.status == ReceiptStatus.PENDING)
            .where(or_(Receipt.next_attempt_at.is_(None), Receipt.next_attempt_at <= func.now()))
            .order_by(Receipt.created_at, Receipt.id)
            .limit(1)
            .with_for_update(skip_locked=True)
            .scalar_subquery()
        )
        statement = (
            update(Receipt)
            .where(Receipt.id == oldest)
            .values(status=ReceiptStatus.PROCESSING, attempts=Receipt.attempts + 1)
            .returning(Receipt)
        )
        result = await self.session.scalars(
            statement, execution_options={"populate_existing": True}
        )
        return result.one_or_none()

    async def reset_stale(self, *, older_than: timedelta, max_attempts: int) -> int:
        """Return receipts stuck in `processing` (a crash) to the queue; give up on repeats."""
        status_type = Receipt.status.type
        statement = (
            update(Receipt)
            .where(
                Receipt.status == ReceiptStatus.PROCESSING,
                Receipt.updated_at < func.now() - older_than,
            )
            .values(
                status=case(
                    (Receipt.attempts >= max_attempts, literal(ReceiptStatus.FAILED, status_type)),
                    else_=literal(ReceiptStatus.PENDING, status_type),
                ),
                error_message=case(
                    (Receipt.attempts >= max_attempts, "processing_interrupted"), else_=None
                ),
            )
            .returning(Receipt.id)
        )
        return len((await self.session.scalars(statement)).all())

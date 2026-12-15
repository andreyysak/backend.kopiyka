from collections.abc import Sequence
from datetime import datetime, timedelta

from sqlalchemy import case, func, literal, or_, select, update
from sqlalchemy.orm import selectinload

from app.db.models import Expense, Receipt, ReceiptStatus
from app.repositories.base import BaseRepository


class ReceiptRepository(BaseRepository[Receipt]):
    model = Receipt

    async def get_for_user(self, receipt_id: int, user_id: int) -> Receipt | None:
        query = (
            select(Receipt)
            .where(Receipt.id == receipt_id, Receipt.user_id == user_id)
            .options(selectinload(Receipt.items))
            .execution_options(populate_existing=True)
        )
        return await self.session.scalar(query)

    async def search(
        self, user_id: int, *, status: ReceiptStatus | None, page: int, size: int
    ) -> tuple[Sequence[Receipt], int]:
        conditions = [Receipt.user_id == user_id]
        if status is not None:
            conditions.append(Receipt.status == status)
        total = await self.session.scalar(
            select(func.count()).select_from(Receipt).where(*conditions)
        )
        query = (
            select(Receipt)
            .where(*conditions)
            .options(selectinload(Receipt.items))
            .order_by(Receipt.created_at.desc(), Receipt.id.desc())
            .limit(size)
            .offset((page - 1) * size)
            .execution_options(populate_existing=True)
        )
        return (await self.session.scalars(query)).all(), total or 0

    async def expense_ids(self, receipt_ids: Sequence[int]) -> dict[int, int]:
        """receipt id -> id of its expense, for those that still have one."""
        query = select(Expense.receipt_id, Expense.id).where(
            Expense.receipt_id.in_(receipt_ids), Expense.deleted_at.is_(None)
        )
        rows = (await self.session.execute(query)).all()
        # The column is nullable, but the rows were selected by these ids
        return {receipt_id: expense_id for receipt_id, expense_id in rows if receipt_id}

    async def count_since(self, user_id: int, moment: datetime) -> int:
        query = select(func.count()).where(Receipt.user_id == user_id, Receipt.created_at >= moment)
        return await self.session.scalar(query) or 0

    async def expense_of(self, receipt_id: int) -> Expense | None:
        """Deleted ones too: a receipt can never have a second expense."""
        query = select(Expense).where(Expense.receipt_id == receipt_id)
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

    async def recent_outcomes(self, limit: int) -> Sequence[tuple[int, ReceiptStatus, str | None]]:
        """How the latest finished recognitions ended, newest first: (id, status, error code)."""
        query = (
            select(Receipt.id, Receipt.status, Receipt.error_message)
            .where(
                Receipt.processed_at.is_not(None),
                Receipt.status.in_(
                    [
                        ReceiptStatus.PARSED,
                        ReceiptStatus.CONFIRMED,
                        ReceiptStatus.DUPLICATE,
                        ReceiptStatus.FAILED,
                    ]
                ),
            )
            .order_by(Receipt.processed_at.desc(), Receipt.id.desc())
            .limit(limit)
        )
        return [(row[0], row[1], row[2]) for row in await self.session.execute(query)]

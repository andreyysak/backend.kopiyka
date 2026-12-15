"""One purchase must not become two expenses: a card payment and the photo of its receipt.

The bank brings the amount and the exact time, the receipt brings the seller and the lines.
Whichever comes second completes the expense that is already there. Only an unambiguous match
is merged: with two candidates the user would be shown the wrong one, so both are kept.
"""

from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Expense, ExpenseSource
from app.repositories.expenses import ExpenseRepository

# The receipt prints the time of the sale, the bank the time of the authorisation: minutes apart.
# A guess to be tuned on real receipts and statements
MATCH_WINDOW = timedelta(minutes=30)


class PurchaseMatcher:
    def __init__(self, session: AsyncSession, window: timedelta = MATCH_WINDOW) -> None:
        self.expenses = ExpenseRepository(session)
        self.window = window

    async def bank_expense_for_receipt(
        self, user_id: int, amount: Decimal, currency: str, printed_at: datetime | None
    ) -> Expense | None:
        """The card payment a freshly recognised receipt belongs to."""
        if printed_at is None:  # without the time of the sale there is nothing to compare
            return None
        return await self._only(user_id, amount, currency, printed_at, ExpenseSource.BANK)

    async def receipt_expense_for_bank(
        self, user_id: int, amount: Decimal, currency: str, paid_at: datetime
    ) -> Expense | None:
        """The expense of a receipt that was uploaded before its payment reached us."""
        return await self._only(user_id, amount, currency, paid_at, ExpenseSource.RECEIPT)

    async def _only(
        self,
        user_id: int,
        amount: Decimal,
        currency: str,
        at: datetime,
        source: ExpenseSource,
    ) -> Expense | None:
        found = await self.expenses.same_purchase(
            user_id, amount=amount, currency=currency, at=at, window=self.window, source=source
        )
        return found[0] if len(found) == 1 else None

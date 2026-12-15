"""`amount_base`: an expense in the user's base currency, at the rate of the day it was spent."""

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Expense, User
from app.rates.table import RateTable
from app.repositories.rates import RateRepository


def spent_day(expense: Expense, timezone: str) -> date:
    """The calendar day in the user's timezone; an expense without a time yet is from now."""
    moment = expense.spent_at or datetime.now(UTC)
    return moment.astimezone(ZoneInfo(timezone)).date()


class CurrencyService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.rates = RateRepository(session)
        self._table: RateTable | None = None

    async def _rates(self) -> RateTable:
        if self._table is None:
            self._table = await self.rates.table()
        return self._table

    async def apply(self, expense: Expense, user: User) -> None:
        """Set `amount_base`. Same currency needs no rate, so the table is read only when needed."""
        if expense.currency == user.default_currency:
            expense.amount_base = expense.amount
            return
        table = await self._rates()
        expense.amount_base = table.convert(
            expense.amount,
            expense.currency,
            user.default_currency,
            spent_day(expense, user.timezone),
        )

    async def recompute_user(self, user: User) -> None:
        """The base currency changed: every sum of the user is in the old one."""
        query = select(Expense).where(Expense.user_id == user.id)
        for expense in (await self.session.scalars(query)).all():
            await self.apply(expense, user)
        await self.session.flush()

    async def fill_missing(self) -> int:
        """Convert what waited for a rate. Returns how many got a sum."""
        query = (
            select(Expense, User)
            .join(User, User.id == Expense.user_id)
            .where(Expense.amount_base.is_(None))
        )
        filled = 0
        for expense, user in (await self.session.execute(query)).all():
            await self.apply(expense, user)
            filled += expense.amount_base is not None
        await self.session.flush()
        return filled

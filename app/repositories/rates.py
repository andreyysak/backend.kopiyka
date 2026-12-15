from collections.abc import Mapping
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ExchangeRate
from app.rates.table import RateTable


class RateRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def save(self, day: date, rates: Mapping[str, Decimal]) -> None:
        """Idempotent: the bank may correct a day."""
        if not rates:
            return
        statement = insert(ExchangeRate).values(
            [{"day": day, "currency": code, "rate_to_uah": rate} for code, rate in rates.items()]
        )
        await self.session.execute(
            statement.on_conflict_do_update(
                index_elements=["day", "currency"],
                set_={"rate_to_uah": statement.excluded.rate_to_uah},
            )
        )

    async def table(self) -> RateTable:
        rows = await self.session.execute(
            select(ExchangeRate.day, ExchangeRate.currency, ExchangeRate.rate_to_uah)
        )
        return RateTable((day, currency, rate) for day, currency, rate in rows)

    async def days(self) -> set[date]:
        return set(await self.session.scalars(select(ExchangeRate.day).distinct()))

    async def latest_day(self) -> date | None:
        return await self.session.scalar(select(func.max(ExchangeRate.day)))

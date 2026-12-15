"""Fetches the National Bank rates every few hours; the first run also fills the past month."""

import asyncio
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.rates.nbu import NbuClient, RatesError
from app.repositories.rates import RateRepository
from app.services.currency import CurrencyService

logger = structlog.get_logger(__name__)

HISTORY = timedelta(days=31)
KYIV = ZoneInfo("Europe/Kyiv")  # the bank's calendar


class RateSync:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        client: NbuClient,
        *,
        interval: timedelta,
    ) -> None:
        self.sessionmaker = sessionmaker
        self.client = client
        self.interval = interval

    async def run_forever(self) -> None:
        while True:
            try:
                await self.sync_once()
            except Exception:  # the bank may be down: try again next time
                logger.exception("rates_sync_failed")
            await asyncio.sleep(self.interval.total_seconds())

    async def sync_once(self, today: date | None = None) -> int:
        """Return the number of days saved. Today is always asked again: rates get corrected."""
        today = today or datetime.now(KYIV).date()
        async with self.sessionmaker() as session:
            known = await RateRepository(session).days()
        wanted = {today}
        if not known:  # a new database: expenses of the last month need their rates
            wanted |= {today - timedelta(days=n) for n in range(1, HISTORY.days + 1)}
        else:  # holes after downtime
            wanted |= {
                day
                for n in range(1, HISTORY.days + 1)
                if (day := today - timedelta(days=n)) not in known and day > min(known)
            }
        saved = 0
        for day in sorted(wanted):
            try:
                rates = await self.client.fetch(day)
            except RatesError:
                if day == today:
                    raise
                logger.warning("rates_day_failed", day=day.isoformat(), exc_info=True)
                continue
            if not rates:
                continue
            async with self.sessionmaker.begin() as session:
                await RateRepository(session).save(day, rates)
            saved += 1
        async with self.sessionmaker.begin() as session:
            filled = await CurrencyService(session).fill_missing()
        logger.info("rates_synced", days=saved, converted_expenses=filled)
        return saved

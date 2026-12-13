"""Periodically reads the owner's statements. Webhooks need a public address: after deploy."""

import asyncio
from datetime import UTC, datetime, timedelta

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.monobank.client import (
    MAX_STATEMENT_PERIOD,
    MonobankAuthError,
    MonobankClient,
    MonobankError,
    StatementItem,
)
from app.repositories.bank import BankRepository
from app.repositories.users import UserRepository
from app.services.bank_import import BankImportService

logger = structlog.get_logger(__name__)

FIRST_IMPORT = timedelta(days=31)
# Read a bit again: operations can appear late and held amounts can change
OVERLAP = timedelta(days=2)


class MonobankSync:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        client: MonobankClient,
        *,
        owner_telegram_id: int,
        interval: timedelta,
    ) -> None:
        self.sessionmaker = sessionmaker
        self.client = client
        self.owner_telegram_id = owner_telegram_id
        self.interval = interval

    async def run_forever(self) -> None:
        while True:
            try:
                await self.sync_once()
            except MonobankAuthError:
                logger.error("monobank_token_rejected", hint="check MONOBANK_TOKEN and restart")
                return  # retrying a bad token only gets it rate limited
            except Exception:
                logger.exception("monobank_sync_failed")
            await asyncio.sleep(self.interval.total_seconds())

    async def sync_once(self) -> int:
        """Return the number of new expenses. No transaction is held while waiting on the bank."""
        async with self.sessionmaker() as session:
            user = await UserRepository(session).get_by_telegram_id(self.owner_telegram_id)
            if user is None:
                logger.warning("monobank_owner_unknown", hint="send /start to the bot")
                return 0
            cursors = await BankRepository(session).cursors(user.id)

        info = await self.client.client_info()
        now = datetime.now(UTC)
        statements: dict[str, list[StatementItem]] = {}
        for account in info.accounts:
            since = cursors[account.id] - OVERLAP if account.id in cursors else now - FIRST_IMPORT
            try:
                statements[account.id] = await self._read(account.id, since, now)
            except MonobankAuthError:
                raise
            except MonobankError:  # one account must not block the others; retried next time
                logger.warning("monobank_account_failed", exc_info=True)

        async with self.sessionmaker.begin() as session:
            created = await BankImportService(session).import_statements(user, info, statements)
            for account_id in statements:
                await BankRepository(session).save_cursor(user.id, account_id, now)
        logger.info("monobank_synced", accounts=len(statements), new_expenses=created)
        return created

    async def _read(self, account_id: str, since: datetime, until: datetime) -> list[StatementItem]:
        items: list[StatementItem] = []
        while since < until:  # a long pause is read in several periods
            end = min(since + MAX_STATEMENT_PERIOD, until)
            items += await self.client.statement(account_id, since, end)
            since = end
        return items

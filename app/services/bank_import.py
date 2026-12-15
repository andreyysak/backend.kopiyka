from datetime import UTC, datetime
from decimal import Decimal

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import BankTransaction, Expense, ExpenseSource, User
from app.monobank import rules
from app.monobank.client import Account, ClientInfo, StatementItem
from app.repositories.bank import BankRepository
from app.repositories.categories import CategoryRepository
from app.repositories.expenses import ExpenseRepository
from app.services.categorizer import Categorizer
from app.services.currency import CurrencyService
from app.services.matching import PurchaseMatcher

logger = structlog.get_logger(__name__)


def _money(minor_units: int) -> Decimal:
    return Decimal(minor_units).scaleb(-2)


class BankImportService:
    """Turns fetched statements into expenses. Never overwrites what the user has changed."""

    def __init__(self, session: AsyncSession) -> None:
        self.bank = BankRepository(session)
        self.expenses = ExpenseRepository(session)
        self.categories = CategoryRepository(session)
        self.categorizer = Categorizer(session)
        self.currency = CurrencyService(session)
        self.matcher = PurchaseMatcher(session)

    async def import_statements(
        self, user: User, info: ClientInfo, statements: dict[str, list[StatementItem]]
    ) -> int:
        """Return the number of new expenses."""
        accounts = {account.id: account for account in info.accounts}
        visible = await self.categories.list_for_user(user.id)
        category_ids = {c.name: c.id for c in visible if c.is_system}
        known = await self.bank.by_external_ids(
            user.id, [item.id for items in statements.values() for item in items]
        )
        created = 0
        for account_id, items in statements.items():
            account = accounts[account_id]
            currency = rules.CURRENCIES.get(account.currency_code)
            if currency is None:
                logger.warning("bank_unknown_currency", code=account.currency_code)
                continue
            for item in sorted(items, key=lambda i: i.time):
                if item.amount >= 0:  # incoming money, card checks
                    continue
                if seen := known.get(item.id):
                    await self._update_amount(user, seen, _money(-item.amount))
                    continue
                expense = None
                if not self._is_skipped(item, account, statements, info):
                    expense = await self._completed_receipt(user, item, currency)
                    if expense is None:
                        expense = await self._new_expense(user, item, currency, category_ids)
                        created += 1
                known[item.id] = await self.bank.add(
                    BankTransaction(
                        user_id=user.id,
                        external_id=item.id,
                        account_id=account_id,
                        time=datetime.fromtimestamp(item.time, UTC),
                        amount=_money(-item.amount),
                        currency=currency,
                        operation_amount=_money(-item.operation_amount),
                        mcc=item.mcc,
                        description=item.description,
                        expense_id=expense.id if expense else None,
                    )
                )
        return created

    async def _completed_receipt(
        self, user: User, item: StatementItem, currency: str
    ) -> Expense | None:
        """The receipt of this payment came first: the payment only completes its expense."""
        paid_at = datetime.fromtimestamp(item.time, UTC)
        expense = await self.matcher.receipt_expense_for_bank(
            user.id, _money(-item.amount), currency, paid_at
        )
        if expense is not None:
            expense.spent_at = paid_at  # the bank knows the time better than the receipt
            await self.currency.apply(expense, user)
            await self.expenses.session.flush()
        return expense

    async def _new_expense(
        self, user: User, item: StatementItem, currency: str, category_ids: dict[str, int]
    ) -> Expense:
        learned = await self.categorizer.learned(user.id, item.description[:255])
        expense = Expense(
            user_id=user.id,
            amount=_money(-item.amount),
            currency=currency,
            spent_at=datetime.fromtimestamp(item.time, UTC),
            merchant=item.description[:255] or None,
            note=item.comment,
            category_id=learned or category_ids.get(rules.category_name(item.mcc)),
            source=ExpenseSource.BANK,
        )
        await self.currency.apply(expense, user)
        return await self.expenses.add(expense)

    @staticmethod
    def _is_skipped(
        item: StatementItem,
        account: Account,
        statements: dict[str, list[StatementItem]],
        info: ClientInfo,
    ) -> bool:
        return item.mcc in rules.CASH_MCC or rules.is_own_transfer(
            item, account.id, statements, info.accounts, info.jars
        )

    async def _update_amount(self, user: User, seen: BankTransaction, amount: Decimal) -> None:
        """A held amount can change when it settles. Follow it unless the user edited the sum."""
        if seen.amount == amount:
            return
        if seen.expense_id is not None:
            expense = await self.expenses.get_for_user(seen.expense_id, user.id)
            if expense and (expense.amount, expense.currency) == (seen.amount, seen.currency):
                expense.amount = amount
                await self.currency.apply(expense, user)
        seen.amount = amount
        await self.bank.session.flush()

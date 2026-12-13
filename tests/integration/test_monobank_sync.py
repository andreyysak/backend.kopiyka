from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import BankTransaction, Category, Expense, ExpenseSource, User
from app.monobank.client import Account, ClientInfo, Jar, MonobankError, StatementItem
from app.monobank.sync import FIRST_IMPORT, OVERLAP, MonobankSync

NOW = int(datetime.now(UTC).timestamp()) - 3600
BLACK = Account(id="black", currency_code=980, iban="UA1")
WHITE = Account(id="white", currency_code=980, iban="UA2")
EURO = Account(id="euro", currency_code=978, iban="UA3")


def operation(op_id: str, amount: int = -12550, mcc: int = 5411, **fields: object) -> StatementItem:
    values = {"description": "Сільпо", "time": NOW, "operation_amount": amount} | fields
    return StatementItem(id=op_id, amount=amount, mcc=mcc, **values)


class FakeBank:
    def __init__(self, *accounts: Account, jars: list[Jar] | None = None) -> None:
        self.info = ClientInfo(accounts=list(accounts) or [BLACK], jars=jars or [])
        self.items: dict[str, list[StatementItem]] = {}
        self.periods: list[tuple[str, datetime, datetime]] = []
        self.broken: set[str] = set()

    async def client_info(self) -> ClientInfo:
        return self.info

    async def statement(self, account_id: str, since: datetime, until: datetime) -> list:
        if account_id in self.broken:
            raise MonobankError("boom")
        self.periods.append((account_id, since, until))
        return self.items.get(account_id, [])


def make_sync(
    sessionmaker: async_sessionmaker[AsyncSession], bank: FakeBank, owner: int
) -> MonobankSync:
    return MonobankSync(sessionmaker, bank, owner_telegram_id=owner, interval=timedelta(minutes=1))  # type: ignore[arg-type]


async def expenses(session: AsyncSession) -> list[Expense]:
    query = select(Expense).order_by(Expense.id).execution_options(populate_existing=True)
    return list(await session.scalars(query))


async def test_payment_becomes_an_expense_once(
    sessionmaker: async_sessionmaker[AsyncSession], session: AsyncSession, user: User
) -> None:
    session.add(Category(name="Продукти"))
    await session.commit()
    bank = FakeBank(BLACK, EURO)
    bank.items = {
        "black": [operation("a", comment="вечеря")],
        "euro": [operation("b", -635, mcc=1234, description="Lidl")],
    }
    sync = make_sync(sessionmaker, bank, user.telegram_id)

    assert await sync.sync_once() == 2
    assert await sync.sync_once() == 0

    first, second = await expenses(session)
    assert (first.amount, first.currency, first.merchant, first.note) == (
        Decimal("125.50"),
        "UAH",
        "Сільпо",
        "вечеря",
    )
    assert first.source == ExpenseSource.BANK and first.category_id is not None
    assert first.spent_at == datetime.fromtimestamp(NOW, UTC)
    assert (second.amount, second.currency, second.category_id) == (Decimal("6.35"), "EUR", None)


async def test_what_is_not_spending_is_skipped(
    sessionmaker: async_sessionmaker[AsyncSession], session: AsyncSession, user: User
) -> None:
    bank = FakeBank(BLACK, WHITE, jars=[Jar(id="j", title="Відпустка")])
    bank.items = {
        "black": [
            operation("salary", 100_000),
            operation("to-white", -5000, mcc=4829),
            operation("by-iban", -100, mcc=4829, counter_iban="UA2", time=NOW + 500),
            operation("jar", -200, mcc=4829, description="На банку «Відпустка»", time=NOW + 900),
            operation("cash", -20000, mcc=6011),
            operation("to-friend", -300, mcc=4829, description="Переказ другу", time=NOW + 2000),
        ],
        "white": [operation("from-black", 5000, mcc=4829, time=NOW + 2)],
    }

    assert await make_sync(sessionmaker, bank, user.telegram_id).sync_once() == 1

    assert [e.amount for e in await expenses(session)] == [Decimal("3.00")]
    seen = await session.scalar(select(func.count()).select_from(BankTransaction))
    assert seen == 5  # every outgoing operation is remembered


@pytest.mark.parametrize(
    ("edited", "expected"), [(None, Decimal("130.00")), (Decimal("1.00"), Decimal("1.00"))]
)
async def test_settled_amount_does_not_overwrite_user_edits(
    sessionmaker: async_sessionmaker[AsyncSession],
    session: AsyncSession,
    user: User,
    edited: Decimal | None,
    expected: Decimal,
) -> None:
    bank = FakeBank()
    bank.items = {"black": [operation("a", hold=True)]}
    sync = make_sync(sessionmaker, bank, user.telegram_id)
    await sync.sync_once()
    [expense] = await expenses(session)
    expense.merchant = "Моя назва"
    if edited:
        expense.amount = edited
    await session.commit()

    bank.items = {"black": [operation("a", -13000)]}
    await sync.sync_once()

    [expense] = await expenses(session)
    assert (expense.amount, expense.merchant) == (expected, "Моя назва")


async def test_deleted_expense_does_not_come_back(
    sessionmaker: async_sessionmaker[AsyncSession], session: AsyncSession, user: User
) -> None:
    bank = FakeBank()
    bank.items = {"black": [operation("a"), operation("b")]}
    sync = make_sync(sessionmaker, bank, user.telegram_id)
    await sync.sync_once()
    soft, hard = await expenses(session)
    soft.deleted_at = func.now()
    await session.delete(hard)
    await session.commit()

    assert await sync.sync_once() == 0
    assert len(await expenses(session)) == 1


async def test_periods_cursors_and_a_failing_account(
    sessionmaker: async_sessionmaker[AsyncSession], user: User
) -> None:
    bank = FakeBank(BLACK, WHITE)
    bank.broken = {"white"}
    sync = make_sync(sessionmaker, bank, user.telegram_id)

    await sync.sync_once()
    [(_, first_since, first_until)] = bank.periods
    assert first_until - first_since == FIRST_IMPORT

    bank.broken = set()
    bank.periods.clear()
    await sync.sync_once()

    periods = {account: since for account, since, _ in bank.periods}
    assert periods["black"] == first_until - OVERLAP
    assert datetime.now(UTC) - periods["white"] >= FIRST_IMPORT  # it was never read


async def test_nothing_happens_until_the_owner_is_registered(
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    bank = FakeBank()

    assert await make_sync(sessionmaker, bank, owner=1).sync_once() == 0
    assert bank.periods == []

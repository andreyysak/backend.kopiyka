import asyncio
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import Budget, ExchangeRate, Expense, User
from app.rates.nbu import RatesError
from app.rates.sync import HISTORY, RateSync
from app.repositories.rates import RateRepository
from app.services.analytics import AnalyticsService, Granularity, Period
from app.services.budgets import BudgetService
from app.services.currency import CurrencyService
from app.services.expenses import ExpenseService
from app.services.users import UserService
from tests.integration.test_monobank_sync import EURO, NOW, FakeBank, make_sync, operation

DAY = date(2026, 12, 10)
NOON = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


async def save_rates(session: AsyncSession, day: date = DAY, **rates: str) -> None:
    await RateRepository(session).save(day, {code: Decimal(rate) for code, rate in rates.items()})
    await session.flush()


async def fresh(session: AsyncSession, expense: Expense) -> Expense:
    await session.refresh(expense)
    return expense


async def test_foreign_expense_is_converted_on_create(session: AsyncSession, user: User) -> None:
    await save_rates(session, USD="41.50")

    expense = await ExpenseService(session).create(
        user, amount=Decimal("10.00"), currency="USD", spent_at=NOON
    )

    assert (expense.amount, expense.currency) == (Decimal("10.00"), "USD")
    assert expense.amount_base == Decimal("415.00")


async def test_own_currency_needs_no_rates(session: AsyncSession, user: User) -> None:
    expense = await ExpenseService(session).create(user, amount=Decimal("80.00"), spent_at=NOON)

    assert expense.amount_base == Decimal("80.00")


async def test_usd_expense_lands_in_the_monthly_uah_total(
    session: AsyncSession, user: User
) -> None:
    await save_rates(session, USD="41.50")
    service = ExpenseService(session)
    await service.create(user, amount=Decimal("10.00"), currency="USD", spent_at=NOON)
    await service.create(user, amount=Decimal("100.00"), spent_at=NOON)

    summary = await AnalyticsService(session).summary(user, Period.MONTH, date(2026, 12, 14))

    assert (summary.currency, summary.total, summary.count) == ("UAH", Decimal("515.00"), 2)
    assert summary.other_currencies == {}
    assert [(row.name, row.total) for row in summary.categories] == [(None, Decimal("515.00"))]


async def test_uah_expense_lands_in_the_monthly_total_of_a_eur_user(
    session: AsyncSession, user: User
) -> None:
    await save_rates(session, EUR="50.00")
    await UserService(session).update_preferences(user, default_currency="EUR")
    service = ExpenseService(session)
    await service.create(user, amount=Decimal("500.00"), currency="UAH", spent_at=NOON)
    await service.create(user, amount=Decimal("3.00"), spent_at=NOON)  # in EUR already

    summary = await AnalyticsService(session).summary(user, Period.MONTH, date(2026, 12, 14))

    assert (summary.currency, summary.total, summary.count) == ("EUR", Decimal("13.00"), 2)


async def test_without_a_rate_the_expense_is_reported_apart(
    session: AsyncSession, user: User
) -> None:
    service = ExpenseService(session)
    expense = await service.create(user, amount=Decimal("7.00"), currency="EUR", spent_at=NOON)
    await service.create(user, amount=Decimal("100.00"), spent_at=NOON)

    summary = await AnalyticsService(session).summary(user, Period.MONTH, date(2026, 12, 14))

    assert expense.amount_base is None
    assert (summary.total, summary.count) == (Decimal("100.00"), 1)
    assert summary.other_currencies == {"EUR": Decimal("7.00")}


async def test_waiting_expenses_are_converted_when_the_rates_arrive(
    session: AsyncSession, user: User, other_user: User
) -> None:
    other_user.default_currency = "USD"
    service = ExpenseService(session)
    mine = await service.create(user, amount=Decimal("7.00"), currency="EUR", spent_at=NOON)
    theirs = await service.create(
        other_user, amount=Decimal("41.00"), currency="UAH", spent_at=NOON
    )
    assert mine.amount_base is None and theirs.amount_base is None
    await save_rates(session, EUR="48.00", USD="41.00")

    assert await CurrencyService(session).fill_missing() == 2

    assert (await fresh(session, mine)).amount_base == Decimal("336.00")
    assert (await fresh(session, theirs)).amount_base == Decimal("1.00")
    assert await CurrencyService(session).fill_missing() == 0


async def test_the_rate_of_the_day_of_the_expense_is_used(
    session: AsyncSession, user: User
) -> None:
    await save_rates(session, DAY - timedelta(days=5), USD="40.00")
    await save_rates(session, DAY, USD="42.00")
    service = ExpenseService(session)

    old = await service.create(
        user, amount=Decimal("1.00"), currency="USD", spent_at=NOON - timedelta(days=5)
    )
    new = await service.create(user, amount=Decimal("1.00"), currency="USD", spent_at=NOON)

    assert (old.amount_base, new.amount_base) == (Decimal("40.00"), Decimal("42.00"))


async def test_the_day_follows_the_users_timezone(session: AsyncSession, user: User) -> None:
    await save_rates(session, DAY, USD="41.00")
    await save_rates(session, DAY + timedelta(days=1), USD="43.00")
    # 22:30 UTC on the 10th is already the 11th in Kyiv
    late = datetime(2026, 12, 10, 22, 30, tzinfo=UTC)

    expense = await ExpenseService(session).create(
        user, amount=Decimal("1.00"), currency="USD", spent_at=late
    )

    assert expense.amount_base == Decimal("43.00")


async def test_editing_converts_again(session: AsyncSession, user: User) -> None:
    await save_rates(session, USD="41.00", EUR="48.00")
    service = ExpenseService(session)
    expense = await service.create(user, amount=Decimal("10.00"), currency="USD", spent_at=NOON)

    changed = await service.update(user.id, expense.id, {"amount": Decimal("20.00")})
    assert changed.amount_base == Decimal("820.00")

    changed = await service.update(user.id, expense.id, {"currency": "EUR"})
    assert changed.amount_base == Decimal("960.00")

    changed = await service.update(user.id, expense.id, {"currency": "UAH"})
    assert changed.amount_base == Decimal("20.00")

    unchanged = await service.update(user.id, expense.id, {"note": "тест"})
    assert unchanged.amount_base == Decimal("20.00")


async def test_changing_the_base_currency_converts_everything_again(
    client: AsyncClient,
    session: AsyncSession,
    user: User,
    other_user: User,
    auth_headers: dict[str, str],
) -> None:
    await save_rates(session, USD="40.00")
    service = ExpenseService(session)
    uah = await service.create(user, amount=Decimal("400.00"), spent_at=NOON)
    usd = await service.create(user, amount=Decimal("5.00"), currency="USD", spent_at=NOON)
    stranger = await service.create(other_user, amount=Decimal("9.00"), spent_at=NOON)

    response = await client.patch(
        "/api/v1/auth/me", json={"default_currency": "USD"}, headers=auth_headers
    )

    assert response.status_code == 200
    assert (await fresh(session, uah)).amount_base == Decimal("10.00")
    assert (await fresh(session, usd)).amount_base == Decimal("5.00")
    assert (await fresh(session, stranger)).amount_base == Decimal("9.00")  # not theirs


async def test_unchanged_preferences_do_not_convert_again(
    session: AsyncSession, user: User
) -> None:
    expense = await ExpenseService(session).create(user, amount=Decimal("1.00"), spent_at=NOON)
    expense.amount_base = Decimal("999.00")  # would be overwritten by a recompute

    await UserService(session).update_preferences(
        user, timezone=user.timezone, default_currency=user.default_currency
    )

    assert expense.amount_base == Decimal("999.00")


async def test_a_new_timezone_may_move_an_expense_to_another_rate_day(
    session: AsyncSession, user: User
) -> None:
    await save_rates(session, DAY, USD="41.00")
    await save_rates(session, DAY + timedelta(days=1), USD="43.00")
    late = datetime(2026, 12, 10, 22, 30, tzinfo=UTC)
    expense = await ExpenseService(session).create(
        user, amount=Decimal("1.00"), currency="USD", spent_at=late
    )
    assert expense.amount_base == Decimal("43.00")  # Kyiv: already the 11th

    await UserService(session).update_preferences(user, timezone="America/New_York")

    assert (await fresh(session, expense)).amount_base == Decimal("41.00")


async def test_the_api_shows_the_base_amount(
    client: AsyncClient, session: AsyncSession, auth_headers: dict[str, str]
) -> None:
    await save_rates(session, date.today(), EUR="48.00")

    created = await client.post(
        "/api/v1/expenses", json={"amount": "6.35", "currency": "EUR"}, headers=auth_headers
    )
    waiting = await client.post(
        "/api/v1/expenses", json={"amount": "1.00", "currency": "PLN"}, headers=auth_headers
    )

    assert created.json()["amount_base"] == "304.80"
    assert waiting.json()["amount_base"] is None


async def test_a_budget_in_the_base_currency_counts_converted_expenses(
    session: AsyncSession, user: User
) -> None:
    await save_rates(session, USD="40.00")
    session.add(Budget(user_id=user.id, amount=Decimal(1000), currency="UAH"))
    service = ExpenseService(session)
    await service.create(user, amount=Decimal("600.00"), spent_at=NOON)
    await service.create(user, amount=Decimal("10.00"), currency="USD", spent_at=NOON)  # 400
    await service.create(user, amount=Decimal("3.00"), currency="PLN", spent_at=NOON)  # no rate

    (progress,) = await BudgetService(session).get_budget_progress(user, DAY)

    assert (progress.spent, progress.remaining) == (Decimal("1000.00"), Decimal("0.00"))


async def test_a_budget_in_another_currency_counts_only_that_currency(
    session: AsyncSession, user: User
) -> None:
    await save_rates(session, USD="40.00")
    session.add(Budget(user_id=user.id, amount=Decimal(100), currency="USD"))
    service = ExpenseService(session)
    await service.create(user, amount=Decimal("600.00"), spent_at=NOON)
    await service.create(user, amount=Decimal("30.00"), currency="USD", spent_at=NOON)

    (progress,) = await BudgetService(session).get_budget_progress(user, DAY)

    assert progress.spent == Decimal("30.00")


async def test_top_lists_use_the_base_amounts(session: AsyncSession, user: User) -> None:
    await save_rates(session, USD="40.00")
    service = ExpenseService(session)
    await service.create(
        user, amount=Decimal("10.00"), currency="USD", merchant="Shop", spent_at=NOON
    )
    await service.create(user, amount=Decimal("100.00"), merchant="Shop", spent_at=NOON)

    analytics = AnalyticsService(session)
    shops = await analytics.top_merchants(user, DAY, DAY, 5)
    series = await analytics.timeseries(user, DAY, DAY, Granularity.DAY)

    assert [(shop.merchant, shop.total, shop.visits) for shop in shops] == [
        ("Shop", Decimal("500.00"), 2)
    ]
    assert [(bucket.start, bucket.total) for bucket in series] == [(DAY, Decimal("500.00"))]


async def test_foreign_bank_payments_are_converted(
    sessionmaker: async_sessionmaker[AsyncSession], session: AsyncSession, user: User
) -> None:
    await save_rates(session, date.fromtimestamp(NOW), EUR="48.00")
    await session.commit()
    bank = FakeBank(EURO)
    bank.items = {"euro": [operation("b", -635, mcc=1234, description="Lidl")]}

    assert await make_sync(sessionmaker, bank, user.telegram_id).sync_once() == 1

    expense = await session.scalar(
        select(Expense).where(Expense.user_id == user.id).execution_options(populate_existing=True)
    )
    assert expense is not None and expense.currency == "EUR"
    assert expense.amount_base == Decimal("304.80")


class FakeNbu:
    def __init__(self, *, fail: set[date] | None = None, empty: set[date] | None = None) -> None:
        self.asked: list[date] = []
        self.fail = fail or set()
        self.empty = empty or set()

    async def fetch(self, day: date) -> dict[str, Decimal]:
        self.asked.append(day)
        if day in self.fail:
            raise RatesError("down")
        return {} if day in self.empty else {"USD": Decimal("40.00") + day.day}


def make_rate_sync(sessionmaker: async_sessionmaker[AsyncSession], nbu: FakeNbu) -> RateSync:
    return RateSync(sessionmaker, nbu, interval=timedelta(hours=1))  # type: ignore[arg-type]


async def saved_days(session: AsyncSession) -> set[date]:
    return set(await session.scalars(select(ExchangeRate.day).distinct()))


async def test_the_first_sync_fills_the_past_month_and_waiting_expenses(
    sessionmaker: async_sessionmaker[AsyncSession], session: AsyncSession, user: User
) -> None:
    today = date(2026, 12, 15)
    expense = await ExpenseService(session).create(
        user, amount=Decimal("1.00"), currency="USD", spent_at=NOON
    )
    await session.commit()
    nbu = FakeNbu()

    saved = await make_rate_sync(sessionmaker, nbu).sync_once(today)

    assert saved == HISTORY.days + 1
    assert await saved_days(session) == {today - timedelta(days=n) for n in range(HISTORY.days + 1)}
    assert (await fresh(session, expense)).amount_base == Decimal("50.00")  # the rate of the 10th


async def test_later_syncs_ask_for_today_and_for_holes(
    sessionmaker: async_sessionmaker[AsyncSession], session: AsyncSession
) -> None:
    today = date(2026, 12, 15)
    await save_rates(session, today - timedelta(days=4), USD="40.00")
    await save_rates(session, today - timedelta(days=2), USD="40.00")
    await save_rates(session, today - timedelta(days=1), USD="40.00")
    await session.commit()
    nbu = FakeNbu()

    await make_rate_sync(sessionmaker, nbu).sync_once(today)

    # The hole on the 12th and the day before the first known one is not asked for: it is old
    assert sorted(nbu.asked) == [today - timedelta(days=3), today]


async def test_a_day_without_publication_is_skipped_and_a_failed_past_day_is_retried_later(
    sessionmaker: async_sessionmaker[AsyncSession], session: AsyncSession
) -> None:
    today = date(2026, 12, 15)
    nbu = FakeNbu(empty={today}, fail={today - timedelta(days=2)})

    saved = await make_rate_sync(sessionmaker, nbu).sync_once(today)

    days = await saved_days(session)
    assert today not in days and today - timedelta(days=2) not in days
    assert saved == len(days) == HISTORY.days - 1


async def test_a_failing_bank_today_is_an_error(
    sessionmaker: async_sessionmaker[AsyncSession], session: AsyncSession
) -> None:
    today = date(2026, 12, 15)

    with pytest.raises(RatesError):
        await make_rate_sync(sessionmaker, FakeNbu(fail={today})).sync_once(today)


async def test_the_loop_survives_a_failure(
    sessionmaker: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    sync = make_rate_sync(sessionmaker, FakeNbu())
    calls = 0

    async def broken(today: date | None = None) -> int:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise asyncio.CancelledError  # end the test loop
        raise RuntimeError("boom")

    monkeypatch.setattr(sync, "sync_once", broken)
    sync.interval = timedelta(seconds=0)

    with pytest.raises(asyncio.CancelledError):
        await sync.run_forever()

    assert calls == 2


async def test_a_corrected_rate_replaces_the_old_one(session: AsyncSession) -> None:
    repo = RateRepository(session)
    await repo.save(DAY, {"USD": Decimal("41.00")})
    await repo.save(DAY, {"USD": Decimal("41.25"), "EUR": Decimal("48.00")})
    await repo.save(DAY, {})  # nothing to write

    table = await repo.table()

    assert table.rate("USD", DAY) == Decimal("41.25")
    assert table.rate("EUR", DAY) == Decimal("48.00")
    assert await repo.latest_day() == DAY
    assert await repo.days() == {DAY}

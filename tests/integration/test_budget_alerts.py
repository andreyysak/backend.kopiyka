import asyncio
from datetime import datetime
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from aiogram.exceptions import TelegramForbiddenError, TelegramNetworkError
from aiogram.methods import SendMessage
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bot.budget_alerter import BudgetAlerter
from app.core.config import Settings
from app.db.models import Budget, Category, User
from tests.integration.test_analytics import spend


class Telegram:
    def __init__(self) -> None:
        self.sent: list[tuple[int, str]] = []
        self.failures: list[type[Exception]] = []

    async def send_message(self, chat_id: int, text: str) -> None:
        if self.failures:
            method = SendMessage(chat_id=chat_id, text=text)
            raise self.failures.pop(0)(method=method, message="no")  # type: ignore[call-arg]
        self.sent.append((chat_id, text))


@pytest.fixture
def telegram() -> Telegram:
    return Telegram()


@pytest.fixture
def alerter(sessionmaker: async_sessionmaker[AsyncSession], telegram: Telegram) -> BudgetAlerter:
    return BudgetAlerter(sessionmaker, telegram, Settings())  # type: ignore[arg-type]


async def budget(session: AsyncSession, user: User, amount: str, **fields: Any) -> Budget:
    item = Budget(user_id=user.id, amount=Decimal(amount), currency="UAH", **fields)
    session.add(item)
    await session.commit()
    return item


async def pay(session: AsyncSession, user: User, amount: str, **fields: Any) -> None:
    now = datetime.now(ZoneInfo(user.timezone)).strftime("%Y-%m-%d %H:%M")
    await spend(session, user, amount, now, **fields)
    await session.commit()


async def test_each_threshold_is_told_once(
    alerter: BudgetAlerter, telegram: Telegram, session: AsyncSession, user: User
) -> None:
    await budget(session, user, "1000")

    await pay(session, user, "799.99")
    assert await alerter.check_once() == 0
    await pay(session, user, "0.01")  # exactly 80%
    assert [await alerter.check_once(), await alerter.check_once()] == [1, 0]
    await pay(session, user, "200")  # exactly 100% is not exceeded yet
    assert await alerter.check_once() == 0
    await pay(session, user, "200")
    assert [await alerter.check_once(), await alerter.check_once()] == [1, 0]

    [(chat, warning), (_, exceeded)] = telegram.sent
    assert chat == user.telegram_id
    assert warning == "⚠️ Бюджет «Загальний»: витрачено 800,00 ₴ із 1 000,00 ₴ (80%)."
    assert exceeded == "🚨 Бюджет «Загальний» перевищено: 1 200,00 ₴ із 1 000,00 ₴ (120%)."


async def test_jumping_over_both_sends_one_message(
    alerter: BudgetAlerter, telegram: Telegram, session: AsyncSession, user: User
) -> None:
    food = Category(name="Їжа", icon="🍞")
    session.add(food)
    await session.commit()
    await budget(session, user, "100", category_id=food.id)
    await pay(session, user, "150", category_id=food.id)

    await alerter.check_once()
    await alerter.check_once()

    [(_, text)] = telegram.sent
    assert text.startswith("🚨 Бюджет «🍞 Їжа» перевищено")


async def test_a_network_failure_is_tried_again(
    alerter: BudgetAlerter, telegram: Telegram, session: AsyncSession, user: User
) -> None:
    await budget(session, user, "100")
    await pay(session, user, "90")
    telegram.failures = [TelegramNetworkError]

    assert [await alerter.check_once(), await alerter.check_once()] == [0, 1]


async def test_a_blocked_bot_is_not_retried(
    alerter: BudgetAlerter, telegram: Telegram, session: AsyncSession, user: User
) -> None:
    await budget(session, user, "100")
    await pay(session, user, "90")
    telegram.failures = [TelegramForbiddenError]

    assert [await alerter.check_once(), await alerter.check_once()] == [0, 0]
    assert telegram.sent == []


@pytest.mark.parametrize("reason", ["inactive_budget", "other_currency", "not_allowed"])
async def test_no_warning(
    sessionmaker: async_sessionmaker[AsyncSession],
    telegram: Telegram,
    session: AsyncSession,
    user: User,
    reason: str,
) -> None:
    await budget(session, user, "100", is_active=reason != "inactive_budget")
    await pay(session, user, "90", currency="EUR" if reason == "other_currency" else "UAH")
    settings = Settings(allowed_telegram_ids="1" if reason == "not_allowed" else "")

    assert await BudgetAlerter(sessionmaker, telegram, settings).check_once() == 0  # type: ignore[arg-type]


async def test_one_failing_user_does_not_silence_the_rest(
    alerter: BudgetAlerter,
    telegram: Telegram,
    session: AsyncSession,
    user: User,
    other_user: User,
) -> None:
    for person in (user, other_user):
        await budget(session, person, "100")
        await pay(session, person, "90")
    telegram.failures = [TelegramNetworkError]

    assert await alerter.check_once() == 1
    assert [chat for chat, _ in telegram.sent] == [other_user.telegram_id]


async def test_the_loop_survives_errors(alerter: BudgetAlerter) -> None:
    calls: list[int] = []
    done = asyncio.Event()

    async def check_once() -> int:
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("database")
        done.set()
        return 0

    alerter.settings = Settings(budget_check_seconds=0.001)
    alerter.check_once = check_once  # type: ignore[method-assign]
    task = asyncio.create_task(alerter.run_forever())
    async with asyncio.timeout(1):
        await done.wait()
    task.cancel()

    assert len(calls) >= 2

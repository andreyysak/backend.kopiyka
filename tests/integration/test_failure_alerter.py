import asyncio
import itertools
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

import pytest
from aiogram.exceptions import TelegramForbiddenError
from aiogram.methods import SendMessage
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bot.failure_alerter import FailureAlerter, message
from app.core.config import Settings
from app.db.models import Receipt, ReceiptStatus, User
from tests.integration.test_models import make_receipt

ADMIN = 777
# Every call gets a later moment: the newest outcome is what the alerter looks at first
CLOCK = (datetime(2026, 12, 1, tzinfo=UTC) + timedelta(seconds=n) for n in itertools.count())


class FakeBot:
    def __init__(self, *, refuse: bool = False) -> None:
        self.sent: list[tuple[int, str]] = []
        self.refuse = refuse

    async def send_message(self, chat_id: int, text: str) -> None:
        if self.refuse:
            raise TelegramForbiddenError(SendMessage(chat_id=chat_id, text=text), "blocked")
        self.sent.append((chat_id, text))


def alerter(
    sessionmaker: async_sessionmaker[AsyncSession],
    bot: FakeBot,
    settings: Settings,
    *,
    admin: int | None = ADMIN,
    streak: int = 3,
) -> FailureAlerter:
    settings = settings.model_copy(
        update={"admin_telegram_id": admin, "failure_alert_streak": streak}
    )
    return FailureAlerter(sessionmaker, bot, settings)  # type: ignore[arg-type]


async def finish(
    session: AsyncSession, user: User, statuses: Sequence[tuple[ReceiptStatus, str | None]]
) -> list[Receipt]:
    """Receipts finished one after another, the first of the list being the oldest."""
    receipts = []
    for status, code in statuses:
        receipt = make_receipt(user, sha256=uuid.uuid4().hex * 2)
        receipt.status, receipt.error_message = status, code
        receipt.processed_at = next(CLOCK)
        session.add(receipt)
        receipts.append(receipt)
    await session.commit()
    return receipts


FAILED = (ReceiptStatus.FAILED, "internal_error")
OK = (ReceiptStatus.PARSED, None)


async def test_a_streak_of_failures_tells_the_admin_once(
    sessionmaker: async_sessionmaker[AsyncSession],
    session: AsyncSession,
    user: User,
    settings: Settings,
) -> None:
    await finish(session, user, [OK, FAILED, FAILED, (ReceiptStatus.FAILED, "total_not_found")])
    bot = FakeBot()
    watch = alerter(sessionmaker, bot, settings)

    assert await watch.check_once() is True
    assert await watch.check_once() is False  # the same streak is not repeated

    ((chat_id, text),) = bot.sent
    assert chat_id == ADMIN and "3 невдач поспіль" in text
    assert "internal_error ×2" in text and "total_not_found ×1" in text


async def test_a_success_in_the_middle_is_not_a_streak(
    sessionmaker: async_sessionmaker[AsyncSession],
    session: AsyncSession,
    user: User,
    settings: Settings,
) -> None:
    await finish(session, user, [FAILED, FAILED, OK, FAILED])
    bot = FakeBot()

    assert await alerter(sessionmaker, bot, settings).check_once() is False
    assert bot.sent == []


async def test_too_few_receipts_and_waiting_ones_are_not_a_streak(
    sessionmaker: async_sessionmaker[AsyncSession],
    session: AsyncSession,
    user: User,
    settings: Settings,
) -> None:
    pending = make_receipt(user, sha256="9" * 64)  # not finished: no processed_at
    session.add(pending)
    await finish(session, user, [FAILED, FAILED])
    bot = FakeBot()

    assert await alerter(sessionmaker, bot, settings).check_once() is False


async def test_a_new_streak_after_a_success_is_told_again(
    sessionmaker: async_sessionmaker[AsyncSession],
    session: AsyncSession,
    user: User,
    settings: Settings,
) -> None:
    await finish(session, user, [FAILED, FAILED, FAILED])
    bot = FakeBot()
    watch = alerter(sessionmaker, bot, settings)
    assert await watch.check_once() is True

    await finish(session, user, [OK])
    assert await watch.check_once() is False
    await finish(session, user, [FAILED, FAILED, FAILED])

    assert await watch.check_once() is True
    assert len(bot.sent) == 2


async def test_without_an_admin_nothing_is_checked_or_sent(
    sessionmaker: async_sessionmaker[AsyncSession],
    session: AsyncSession,
    user: User,
    settings: Settings,
) -> None:
    await finish(session, user, [FAILED, FAILED, FAILED])
    bot = FakeBot()

    assert await alerter(sessionmaker, bot, settings, admin=None).check_once() is False
    assert bot.sent == []


async def test_an_undeliverable_alert_is_tried_again(
    sessionmaker: async_sessionmaker[AsyncSession],
    session: AsyncSession,
    user: User,
    settings: Settings,
) -> None:
    await finish(session, user, [FAILED, FAILED, FAILED])
    bot = FakeBot(refuse=True)
    watch = alerter(sessionmaker, bot, settings)

    assert await watch.check_once() is False
    bot.refuse = False
    assert await watch.check_once() is True


async def test_the_loop_survives_a_failing_check(
    sessionmaker: async_sessionmaker[AsyncSession],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    watch = alerter(sessionmaker, FakeBot(), settings)
    watch.settings = watch.settings.model_copy(update={"failure_check_seconds": 0.001})
    calls = 0

    async def broken() -> bool:
        nonlocal calls
        calls += 1
        if calls == 3:
            raise asyncio.CancelledError
        raise RuntimeError("boom")

    monkeypatch.setattr(watch, "check_once", broken)

    with pytest.raises(asyncio.CancelledError):
        await watch.run_forever()

    assert calls == 3


def test_the_message_names_the_reasons_most_common_first() -> None:
    text = message(4, ["a", "b", "b", None])

    assert "b ×2" in text and text.index("b ×2") < text.index("a ×1") and "? ×1" in text

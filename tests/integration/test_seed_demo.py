from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.db.models import Budget, Expense, Receipt, ReceiptStatus
from app.scripts import seed_demo


@pytest.fixture
def demo_settings(
    settings: Settings,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> Settings:
    monkeypatch.setattr(seed_demo, "create_sessionmaker", lambda engine: sessionmaker)
    return settings.model_copy(update={"storage_dir": tmp_path})


async def test_creates_data_with_files_and_converted_amounts(
    demo_settings: Settings, session: AsyncSession, tmp_path: Path
) -> None:
    await seed_demo.run(demo_settings)

    assert await session.scalar(select(func.count(Expense.id))) > 150
    assert await session.scalar(select(func.count(Budget.id))) == len(seed_demo.BUDGETS)
    without_base = select(func.count(Expense.id)).where(Expense.amount_base.is_(None))
    assert await session.scalar(without_base) == 0
    receipts = (await session.scalars(select(Receipt))).all()
    assert {r.status for r in receipts} == set(seed_demo.RECEIPT_STATUSES)
    assert all((tmp_path / r.storage_key).is_file() for r in receipts)
    failed = [r for r in receipts if r.status is ReceiptStatus.FAILED]
    assert failed and all(r.parsed_total is None and r.error_message for r in failed)


async def test_second_run_adds_nothing(
    demo_settings: Settings, session: AsyncSession, capsys: pytest.CaptureFixture[str]
) -> None:
    await seed_demo.run(demo_settings)
    before = await session.scalar(select(func.count(Expense.id)))
    await seed_demo.run(demo_settings)

    assert await session.scalar(select(func.count(Expense.id))) == before
    assert "Додано витрат: 0" in capsys.readouterr().out


async def test_printed_link_logs_the_demo_user_in(
    demo_settings: Settings, client: AsyncClient, capsys: pytest.CaptureFixture[str]
) -> None:
    await seed_demo.run(demo_settings)
    link = capsys.readouterr().out.split()[-1]
    token = parse_qs(urlsplit(link).query)["token"][0]

    response = await client.post("/api/v1/auth/token-login", json={"token": token})

    assert response.status_code == 200
    assert response.json()["user"]["telegram_id"] == seed_demo.DEMO_TELEGRAM_ID


async def test_refuses_to_run_in_production(settings: Settings) -> None:
    with pytest.raises(SystemExit, match="ENV=dev"):
        await seed_demo.run(settings.model_copy(update={"env": "prod"}))

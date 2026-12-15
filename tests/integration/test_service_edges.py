"""Conflicts and races in the services."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import telegram_auth
from app.core.config import Settings
from app.core.exceptions import ConflictError, UnauthorizedError
from app.db.models import Category, Expense, ReceiptSource, ReceiptStatus, User
from app.receipts.storage import LocalStorage
from app.repositories.categories import CategoryRepository
from app.repositories.rates import RateRepository
from app.services.auth import AuthService
from app.services.categories import CategoryService
from app.services.expenses import ExpenseService
from app.services.receipts import ReceiptService
from tests.images import image_bytes


@pytest.fixture
def storage(tmp_path: Path) -> LocalStorage:
    return LocalStorage(tmp_path)


@pytest.fixture
def service(session: AsyncSession, storage: LocalStorage, settings: Settings) -> ReceiptService:
    return ReceiptService(session, storage, settings)


async def upload(service: ReceiptService, user: User) -> int:
    result = await service.ingest(user, image_bytes(), filename=None, source=ReceiptSource.WEB)
    return result.receipt.id


async def test_the_same_file_arriving_twice_at_once(
    service: ReceiptService, storage: LocalStorage, user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = await upload(service, user)
    lookup = service.receipts.get_by_sha256
    missed = []

    async def not_yet_visible(user_id: int, sha256: str) -> object:
        if not missed:  # the other request has not committed when we look
            missed.append(sha256)
            return None
        return await lookup(user_id, sha256)

    monkeypatch.setattr(service.receipts, "get_by_sha256", not_yet_visible)

    result = await service.ingest(user, image_bytes(), filename=None, source=ReceiptSource.WEB)

    assert (result.receipt.id, result.is_duplicate) == (first, True)
    assert len([path for path in storage.root.rglob("*") if path.is_file()]) == 1


async def test_manual_entry_waits_for_recognition(service: ReceiptService, user: User) -> None:
    receipt_id = await upload(service, user)

    with pytest.raises(ConflictError, match="ще обробляється"):
        await service.enter_manually(user, receipt_id, Decimal(1))


async def test_manual_entry_restores_a_deleted_expense(
    session: AsyncSession, service: ReceiptService, user: User
) -> None:
    receipt = await service.get(user.id, await upload(service, user))
    receipt.status = ReceiptStatus.FAILED
    first = await service.enter_manually(user, receipt.id, Decimal(10), "EUR")
    expense_id = await service.expense_id(first)
    assert expense_id is not None
    await ExpenseService(session).delete(user.id, expense_id)

    await service.enter_manually(user, receipt.id, Decimal(20))

    expense = await session.get_one(Expense, expense_id, populate_existing=True)
    assert (expense.amount, expense.currency, expense.deleted_at) == (Decimal(20), "UAH", None)


async def test_manual_entry_is_converted_to_the_base_currency(
    session: AsyncSession, service: ReceiptService, user: User
) -> None:
    await RateRepository(session).save(date.today(), {"USD": Decimal("40.00")})
    receipt = await service.get(user.id, await upload(service, user))
    receipt.status = ReceiptStatus.FAILED

    first = await service.enter_manually(user, receipt.id, Decimal("5.00"), "USD")
    expense_id = await service.expense_id(first)
    assert expense_id is not None
    expense = await session.get_one(Expense, expense_id, populate_existing=True)
    assert expense.amount_base == Decimal("200.00")

    await service.enter_manually(user, receipt.id, Decimal("7.00"))  # in the user's own currency
    expense = await session.get_one(Expense, expense_id, populate_existing=True)
    assert expense.amount_base == Decimal("7.00")


async def test_receipt_being_processed_cannot_be_deleted(
    service: ReceiptService, user: User
) -> None:
    receipt = await service.get(user.id, await upload(service, user))
    receipt.status = ReceiptStatus.PROCESSING

    with pytest.raises(ConflictError, match="ще обробляється"):
        await service.delete(user.id, receipt.id)


async def test_category_name_taken_by_a_concurrent_request(
    session: AsyncSession, user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = CategoryService(session)
    await service.create(user.id, name="Спорт", icon=None, color=None)
    other = await service.create(user.id, name="Хобі", icon=None, color=None)

    async def sees_nothing(*args: object, **kwargs: object) -> list[Category]:
        return []

    monkeypatch.setattr(CategoryRepository, "list_for_user", sees_nothing)

    with pytest.raises(ConflictError, match="вже існує"):
        await service.create(user.id, name="Спорт", icon=None, color=None)
    with pytest.raises(ConflictError, match="вже існує"):
        await service.update(user.id, other.id, {"name": "Спорт"})


async def test_disabled_user_cannot_use_the_login_widget(
    session: AsyncSession, user: User, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    user.is_active = False
    await session.flush()
    monkeypatch.setattr(telegram_auth, "is_valid", lambda *args: True)
    profile = type(
        "Profile",
        (),
        {
            "id": user.telegram_id,
            "username": None,
            "first_name": "Тест",
            "last_name": None,
            "language_code": None,
        },
    )()

    with pytest.raises(UnauthorizedError):
        await AuthService(session, settings).login_with_telegram(profile, {}, "hash")


async def test_upload_of_too_many_files(client: AsyncClient, auth_headers: dict[str, str]) -> None:
    files = [("files", (f"{n}.jpg", image_bytes(), "image/jpeg")) for n in range(11)]

    response = await client.post("/api/v1/receipts", files=files, headers=auth_headers)

    assert response.json()["error"]["code"] == "too_many_files"

"""Fill the local database with a demo user and data, and print a login link for the web client.

Dev only. Safe to run repeatedly: the data is created once, the link is new every time.
"""

import asyncio
import hashlib
import io
import random
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from PIL import Image
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.db.engine import create_engine
from app.db.models import (
    Budget,
    Category,
    Expense,
    ExpenseSource,
    Receipt,
    ReceiptItem,
    ReceiptSource,
    ReceiptStatus,
    User,
)
from app.db.session import create_sessionmaker
from app.receipts.storage import LocalStorage, Storage
from app.repositories.users import UserRepository
from app.scripts.seed import seed_categories
from app.services.auth import AuthService
from app.services.currency import CurrencyService

DEMO_TELEGRAM_ID = 999_000_001
DAYS = 180

# category: merchants, amount range in UAH, how many expenses
SPENDING = {
    "Продукти": (("Сільпо", "АТБ", "Novus"), (180, 1600), 70),
    "Кафе та ресторани": (("Львівські круасани", "Aroma Kava", "Пузата хата"), (90, 850), 40),
    "Транспорт": (("Uklon", "Bolt", "Укрзалізниця"), (80, 700), 30),
    "Пальне": (("OKKO", "WOG"), (900, 2600), 12),
    "Житло та комуналка": (("Київенерго", "Київстар"), (300, 2800), 12),
    "Здоров'я": (("Аптека АНЦ", "Подорожник"), (120, 1400), 10),
    "Розваги": (("Планета кіно", "Книгарня Є"), (200, 1200), 12),
    "Підписки": (("Netflix", "Spotify"), (150, 400), 12),
}
RECEIPT_ITEMS = ("Молоко 2.5%", "Хліб житній", "Сир твердий", "Кава в зернах", "Яблука")
RECEIPT_STATUSES = (
    [ReceiptStatus.CONFIRMED] * 6 + [ReceiptStatus.PARSED] * 4 + [ReceiptStatus.FAILED] * 2
)
BUDGETS = {None: 40_000, "Продукти": 15_000, "Кафе та ресторани": 5_000}


def _image(number: int) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (360, 640), (240, 240, 235 - number)).save(buffer, format="PNG")
    return buffer.getvalue()


async def _receipt(
    session: AsyncSession,
    storage: Storage,
    user: User,
    number: int,
    status: ReceiptStatus,
    moment: datetime,
    rng: random.Random,
) -> Receipt:
    data = _image(number)
    failed = status is ReceiptStatus.FAILED
    items = [
        ReceiptItem(position=i, name=name, total=Decimal(rng.randint(4500, 32000)) / 100)
        for i, name in enumerate([] if failed else RECEIPT_ITEMS, start=1)
    ]
    receipt = Receipt(
        user_id=user.id,
        status=status,
        source=ReceiptSource.WEB,
        storage_key=await storage.save(data, ext="png"),
        original_filename=f"chek-{number + 1:02}.png",
        mime_type="image/png",
        size_bytes=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
        created_at=moment,
        processed_at=moment,
        items=items,
        error_message="Не вдалося знайти суму на чеку" if failed else None,
    )
    if not failed:
        receipt.parsed_total = sum((item.total for item in items), Decimal(0))
        receipt.parsed_currency = "UAH"
        receipt.parsed_merchant = "Сільпо"
        receipt.parsed_at = moment
    session.add(receipt)
    await session.flush()
    return receipt


async def seed_demo(session: AsyncSession, storage: Storage, user: User, now: datetime) -> int:
    """Create the demo data. Returns how many expenses were added: 0 if they already exist."""
    if await session.scalar(select(Expense.id).where(Expense.user_id == user.id).limit(1)):
        return 0

    await seed_categories(session)
    query = select(Category).where(Category.user_id.is_(None))
    categories = {category.name: category.id for category in await session.scalars(query)}
    rng = random.Random(42)
    currency = CurrencyService(session)
    expenses = []

    for name, (merchants, (low, high), count) in SPENDING.items():
        for _ in range(count):
            expenses.append(
                Expense(
                    category_id=categories[name],
                    amount=Decimal(rng.randint(low * 100, high * 100)) / 100,
                    spent_at=now - timedelta(minutes=rng.randint(0, DAYS * 24 * 60)),
                    merchant=rng.choice(merchants),
                    source=ExpenseSource.MANUAL_WEB,
                )
            )

    for number, status in enumerate(RECEIPT_STATUSES):
        moment = now - timedelta(days=number * 3, hours=2)
        receipt = await _receipt(session, storage, user, number, status, moment, rng)
        if receipt.parsed_total is not None:
            expenses.append(
                Expense(
                    category_id=categories["Продукти"],
                    amount=receipt.parsed_total,
                    spent_at=moment,
                    merchant=receipt.parsed_merchant,
                    source=ExpenseSource.RECEIPT,
                    receipt_id=receipt.id,
                )
            )

    for expense in expenses:
        expense.user_id = user.id
        expense.currency = user.default_currency
        await currency.apply(expense, user)
    session.add_all(expenses)
    session.add_all(
        Budget(
            user_id=user.id,
            category_id=categories[name] if name else None,
            amount=Decimal(amount),
            currency=user.default_currency,
        )
        for name, amount in BUDGETS.items()
    )
    await session.flush()
    return len(expenses)


async def run(settings: Settings) -> None:
    if settings.env != "dev":
        raise SystemExit("seed_demo працює лише з ENV=dev")
    engine = create_engine(settings.database_url)
    async with create_sessionmaker(engine)() as session, session.begin():
        users = UserRepository(session)
        user = await users.get_by_telegram_id(DEMO_TELEGRAM_ID)
        if user is None:
            user = await users.upsert_from_telegram(
                DEMO_TELEGRAM_ID, username="demo", first_name="Демо"
            )
        added = await seed_demo(
            session, LocalStorage(settings.storage_dir), user, datetime.now(UTC)
        )
        link = await AuthService(session, settings).create_login_link(user)
    await engine.dispose()
    print(f"Додано витрат: {added}")
    print(f"Вхід (одноразово, 5 хвилин): {link}")


if __name__ == "__main__":
    asyncio.run(run(get_settings()))

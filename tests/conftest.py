import os

# Set before `app.main` is imported; real environment variables override `.env`.
os.environ["ENV"] = "dev"
os.environ["DATABASE_URL"] = os.environ.get(
    "TEST_DATABASE_URL",
    f"postgresql+asyncpg://{os.environ.get('USER', 'postgres')}@localhost:5432/kopiyka_test",
)
os.environ["BOT_TOKEN"] = "123456:test-token"
os.environ["BOT_MODE"] = "polling"
os.environ["JWT_SECRET"] = "test-secret-that-is-at-least-32-chars"

from collections.abc import AsyncIterator

import pytest
from aiogram import Bot
from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from sqlalchemy import pool
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import Settings

# Tests must not read the developer's .env: it holds real tokens. Set before the app is built
Settings.model_config["env_file"] = None
from app.core.security import create_access_token  # noqa: E402
from app.db.models import User  # noqa: E402
from app.db.session import get_session  # noqa: E402
from app.main import create_app  # noqa: E402


@pytest.fixture(autouse=True)
def bot_commands(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """App startup sets the command menu: record it instead of calling Telegram."""
    calls: list[list[str]] = []

    async def set_my_commands(self: Bot, commands: list, **kwargs: object) -> bool:
        calls.append([item.command for item in commands])
        return True

    monkeypatch.setattr(Bot, "set_my_commands", set_my_commands)
    return calls


@pytest.fixture(scope="session")
def alembic_config() -> Config:
    return Config("alembic.ini")


@pytest.fixture(scope="session")
def schema(alembic_config: Config) -> None:
    """Bring the test database to the latest revision, once per run."""
    command.upgrade(alembic_config, "head")


@pytest.fixture
async def sessionmaker(schema: None) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """Sessions sharing one transaction that is rolled back after the test, commits included."""
    engine = create_async_engine(os.environ["DATABASE_URL"], poolclass=pool.NullPool)
    async with engine.connect() as connection:
        transaction = await connection.begin()
        yield async_sessionmaker(
            bind=connection, expire_on_commit=False, join_transaction_mode="create_savepoint"
        )
        await transaction.rollback()
    await engine.dispose()


@pytest.fixture
async def session(
    sessionmaker: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    async with sessionmaker() as db_session:
        yield db_session


@pytest.fixture
def settings() -> Settings:
    return Settings()


@pytest.fixture
async def client(session: AsyncSession, settings: Settings) -> AsyncIterator[AsyncClient]:
    """API client on the test transaction. The lifespan (bot, engine) is not started."""
    app = create_app(settings)
    app.dependency_overrides[get_session] = lambda: session
    async with AsyncClient(transport=ASGITransport(app), base_url="http://test") as http:
        yield http


@pytest.fixture
async def user(session: AsyncSession) -> User:
    new_user = User(telegram_id=1000, first_name="Тест")
    session.add(new_user)
    await session.flush()
    return new_user


@pytest.fixture
def auth_headers(user: User, settings: Settings) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user.id, settings)}"}


@pytest.fixture
async def other_user(session: AsyncSession) -> User:
    new_user = User(telegram_id=2000, first_name="Інший")
    session.add(new_user)
    await session.flush()
    return new_user

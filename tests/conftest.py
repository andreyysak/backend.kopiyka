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
from alembic import command
from alembic.config import Config
from sqlalchemy import pool
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine


@pytest.fixture(scope="session")
def alembic_config() -> Config:
    return Config("alembic.ini")


@pytest.fixture(scope="session")
def schema(alembic_config: Config) -> None:
    """Bring the test database to the latest revision, once per run."""
    command.upgrade(alembic_config, "head")


@pytest.fixture
async def session(schema: None) -> AsyncIterator[AsyncSession]:
    """A session whose changes are rolled back after the test, commits included."""
    engine = create_async_engine(os.environ["DATABASE_URL"], poolclass=pool.NullPool)
    async with engine.connect() as connection:
        transaction = await connection.begin()
        async with AsyncSession(
            bind=connection, expire_on_commit=False, join_transaction_mode="create_savepoint"
        ) as db_session:
            yield db_session
        await transaction.rollback()
    await engine.dispose()

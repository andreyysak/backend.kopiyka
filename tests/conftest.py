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

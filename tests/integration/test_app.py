import asyncio
from collections.abc import AsyncIterator
from typing import Any

import pytest
from aiogram import Dispatcher
from httpx import ASGITransport, AsyncClient

from app.core.config import Settings
from app.core.exceptions import NotFoundError
from app.main import create_app


@pytest.fixture
async def client(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[AsyncClient]:
    async def fake_polling(self: Dispatcher, *args: Any, **kwargs: Any) -> None:
        await asyncio.Event().wait()  # never talk to Telegram

    monkeypatch.setattr(Dispatcher, "start_polling", fake_polling)
    app = create_app(Settings())  # type: ignore[call-arg]

    @app.get("/boom-domain")
    async def boom_domain() -> None:
        raise NotFoundError("Витрату не знайдено", code="expense_not_found")

    @app.get("/boom")
    async def boom() -> None:
        raise RuntimeError("secret internals")

    @app.get("/typed")
    async def typed(number: int) -> int:
        return number

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app), base_url="http://test") as http,
    ):
        yield http


async def test_health(client: AsyncClient) -> None:
    response = await client.get("/health", headers={"X-Request-ID": "abc-123"})
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "db": "ok"}
    assert response.headers["X-Request-ID"] == "abc-123"


@pytest.mark.parametrize(
    ("path", "status", "code"),
    [
        ("/boom-domain", 404, "expense_not_found"),
        ("/boom", 500, "internal_error"),
        ("/typed?number=x", 422, "validation_error"),
        ("/missing", 404, "not_found"),
    ],
)
async def test_error_format(
    client: AsyncClient, path: str, status: int, code: str
) -> None:
    response = await client.get(path, headers={"Origin": "http://localhost:4200"})
    assert response.status_code == status
    error = response.json()["error"]
    assert error["code"] == code
    assert set(error) == {"code", "message", "details"}
    assert "secret internals" not in response.text
    assert response.headers["X-Request-ID"]
    assert response.headers["access-control-allow-origin"] == "http://localhost:4200"

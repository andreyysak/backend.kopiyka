"""Startup and shutdown, health, webhook, unhandled errors and the command line scripts."""

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import pytest
from aiogram import Bot, Dispatcher
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.types import Message, Receive, Scope, Send

from app import main as app_main
from app.api.middleware import RequestContextMiddleware
from app.bot.failure_alerter import FailureAlerter
from app.bot.middlewares.limits import CLOSED
from app.core.config import Settings
from app.db.session import get_session
from app.monobank.sync import MonobankSync
from app.scripts import export_openapi, seed

SECRET = "webhook-secret"


@asynccontextmanager
async def running(settings: Settings) -> AsyncIterator[tuple[Any, AsyncClient]]:
    app = app_main.create_app(settings)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app), base_url="http://test") as http,
    ):
        yield app, http


async def test_webhook_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    registered: list[tuple[str, dict[str, Any]]] = []
    fed: list[int] = []

    async def set_webhook(self: Bot, url: str, **kwargs: Any) -> bool:
        registered.append((url, kwargs))
        return True

    async def feed_update(self: Dispatcher, bot: Bot, update: Any, **kwargs: Any) -> None:
        fed.append(update.update_id)

    monkeypatch.setattr(Bot, "set_webhook", set_webhook)
    monkeypatch.setattr(Dispatcher, "feed_update", feed_update)
    settings = Settings(
        bot_mode="webhook", webhook_base_url="https://example.test/", webhook_secret=SECRET
    )

    async with running(settings) as (_, http):
        refused = await http.post("/bot/webhook", json={"update_id": 1})
        accepted = await http.post(
            "/bot/webhook",
            json={"update_id": 2},
            headers={"X-Telegram-Bot-Api-Secret-Token": SECRET},
        )

    [(url, options)] = registered
    assert url == "https://example.test/bot/webhook" and options["secret_token"] == SECRET
    assert (refused.status_code, accepted.status_code, fed) == (403, 200, [2])


async def test_webhook_updates_go_through_the_same_routers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    answers: list[str] = []

    async def set_webhook(self: Bot, url: str, **kwargs: Any) -> bool:
        return True

    async def call(self: Bot, method: Any, request_timeout: int | None = None) -> Any:
        answers.append(method.text)

    monkeypatch.setattr(Bot, "set_webhook", set_webhook)
    monkeypatch.setattr(Bot, "__call__", call)
    settings = Settings(
        bot_mode="webhook",
        webhook_base_url="https://example.test",
        webhook_secret=SECRET,
        allowed_telegram_ids="1",  # a stranger is refused without touching the database
    )
    stranger = {"id": 555, "is_bot": False, "first_name": "X"}
    message = {"message_id": 1, "date": 0, "text": "/help", "from": stranger}

    async with running(settings) as (_, http):
        response = await http.post(
            "/bot/webhook",
            json={"update_id": 1, "message": message | {"chat": {"id": 555, "type": "private"}}},
            headers={"X-Telegram-Bot-Api-Secret-Token": SECRET},
        )

    assert response.status_code == 200 and answers == [CLOSED]


async def test_monobank_sync_runs_with_the_app_and_stops_with_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[str] = []

    async def polling(self: Dispatcher, *args: Any, **kwargs: Any) -> None:
        await asyncio.Event().wait()

    async def run_forever(self: MonobankSync) -> None:
        events.append(f"started for {self.owner_telegram_id}")
        try:
            await asyncio.Event().wait()
        finally:
            events.append("stopped")

    monkeypatch.setattr(Dispatcher, "start_polling", polling)
    monkeypatch.setattr(MonobankSync, "run_forever", run_forever)

    async with running(Settings(monobank_token="t", monobank_telegram_id=7)):
        await asyncio.sleep(0)

    assert events == ["started for 7", "stopped"]


async def test_a_crashed_bot_does_not_stop_the_api(monkeypatch: pytest.MonkeyPatch) -> None:
    logged: list[str] = []

    async def polling(self: Dispatcher, *args: Any, **kwargs: Any) -> None:
        raise RuntimeError("telegram is down")

    monkeypatch.setattr(Dispatcher, "start_polling", polling)
    monkeypatch.setattr(app_main.logger, "error", lambda event, **kwargs: logged.append(event))

    async with running(Settings()) as (_, http):
        await asyncio.sleep(0.01)
        response = await http.get("/health")

    assert response.status_code == 200 and logged == ["bot_polling_crashed"]


async def test_health_without_a_database(monkeypatch: pytest.MonkeyPatch) -> None:
    async def polling(self: Dispatcher, *args: Any, **kwargs: Any) -> None:
        await asyncio.Event().wait()

    monkeypatch.setattr(Dispatcher, "start_polling", polling)
    settings = Settings(database_url="postgresql+asyncpg://nobody@127.0.0.1:1/nothing")

    async with running(settings) as (_, http):
        response = await http.get("/health")

    assert (response.status_code, response.json()) == (503, {"status": "error", "db": "error"})


async def test_error_after_the_response_started_is_raised() -> None:
    async def half_sent(scope: Scope, receive: Receive, send: Send) -> None:
        await send({"type": "http.response.start", "status": 200, "headers": []})
        raise RuntimeError("stream broke")

    sent: list[Message] = []

    async def send(message: Message) -> None:
        sent.append(message)

    async def receive() -> Message:
        return {"type": "http.request"}

    scope = {"type": "http", "method": "GET", "path": "/", "headers": []}
    with pytest.raises(RuntimeError, match="stream broke"):
        await RequestContextMiddleware(half_sent)(scope, receive, send)

    assert [message["type"] for message in sent] == ["http.response.start"]


@pytest.mark.parametrize("fails", [False, True])
async def test_request_session_commits_or_rolls_back(fails: bool) -> None:
    done: list[str] = []

    class Session:
        async def __aenter__(self) -> "Session":
            return self

        async def __aexit__(self, *error: object) -> None:
            pass

        @asynccontextmanager
        async def begin(self) -> AsyncIterator[None]:
            try:
                yield
                done.append("commit")
            except RuntimeError:
                done.append("rollback")
                raise

    request: Any = type("Request", (), {})()
    request.app = type("App", (), {})()
    request.app.state = type("State", (), {"sessionmaker": staticmethod(Session)})()
    provider = get_session(request)
    await anext(provider)

    if fails:
        with pytest.raises(RuntimeError):
            await provider.athrow(RuntimeError())
    else:
        assert await anext(provider, None) is None

    assert done == ["rollback" if fails else "commit"]


async def test_seed_script(
    monkeypatch: pytest.MonkeyPatch,
    sessionmaker: async_sessionmaker[AsyncSession],
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(seed, "create_sessionmaker", lambda engine: sessionmaker)

    await seed.main()
    await seed.main()

    first, second = capsys.readouterr().out.splitlines()[-2:]
    assert first == f"Added {len(seed.DEFAULT_CATEGORIES)} system categories"
    assert second == "Added 0 system categories"


def test_openapi_export() -> None:
    schema = json.loads(export_openapi.openapi_json())
    assert "/api/v1/expenses" in schema["paths"]


async def test_the_failure_watch_runs_with_the_app_only_for_an_admin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[str] = []

    async def polling(self: Dispatcher, *args: Any, **kwargs: Any) -> None:
        await asyncio.Event().wait()

    async def run_forever(self: FailureAlerter) -> None:
        events.append(f"watching for {self.settings.admin_telegram_id}")
        try:
            await asyncio.Event().wait()
        finally:
            events.append("stopped")

    monkeypatch.setattr(Dispatcher, "start_polling", polling)
    monkeypatch.setattr(FailureAlerter, "run_forever", run_forever)

    async with running(Settings(admin_telegram_id=7)):
        await asyncio.sleep(0)
    async with running(Settings()):
        await asyncio.sleep(0)

    assert events == ["watching for 7", "stopped"]


async def test_a_failed_startup_still_closes_what_was_opened(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def set_webhook(self: Bot, url: str, **kwargs: Any) -> bool:
        raise RuntimeError("telegram refused")

    monkeypatch.setattr(Bot, "set_webhook", set_webhook)
    settings = Settings(
        bot_mode="webhook", webhook_base_url="https://example.test/", webhook_secret=SECRET
    )

    with pytest.raises(RuntimeError, match="telegram refused"):
        async with running(settings):
            pass

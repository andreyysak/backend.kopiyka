import traceback
from collections.abc import Callable
from datetime import UTC, datetime

import httpx
import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.monobank import client as module
from app.monobank.client import MonobankAuthError, MonobankClient, MonobankError

TOKEN = "secret-token-value"
SINCE, UNTIL = datetime(2026, 12, 1, tzinfo=UTC), datetime(2026, 12, 13, tzinfo=UTC)


class FakeTime:
    def __init__(self) -> None:
        self.now = 1000.0
        self.slept: list[float] = []

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def make_client(
    handler: Callable[[httpx.Request], httpx.Response], clock: FakeTime | None = None
) -> MonobankClient:
    clock = clock or FakeTime()
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return MonobankClient(SecretStr(TOKEN), http, sleep=clock.sleep, clock=lambda: clock.now)


def operation(number: int, moment: int = 1_796_000_000) -> dict[str, object]:
    return {
        "id": f"op{number}",
        "time": moment,
        "description": "Сільпо",
        "mcc": 5411,
        "amount": -12550,
        "operationAmount": -12550,
        "currencyCode": 980,
        "unknownField": True,
    }


async def test_statement_request_and_parsing() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=[operation(1)])

    [item] = await make_client(handler).statement("acc", SINCE, UNTIL)

    assert requests[0].headers["X-Token"] == TOKEN
    assert requests[0].url.path == (
        f"/personal/statement/acc/{int(SINCE.timestamp())}/{int(UNTIL.timestamp())}"
    )
    assert (item.amount, item.operation_amount, item.mcc) == (-12550, -12550, 5411)


async def test_calls_of_one_function_are_spaced() -> None:
    clock = FakeTime()
    client = make_client(lambda request: httpx.Response(200, json=[]), clock)

    await client.statement("a", SINCE, UNTIL)
    await client.statement("b", SINCE, UNTIL)

    assert clock.slept == [module.MIN_INTERVAL]


async def test_too_many_requests_is_retried() -> None:
    clock = FakeTime()
    responses = iter([httpx.Response(429), httpx.Response(200, json={"accounts": []})])

    info = await make_client(lambda request: next(responses), clock).client_info()

    assert info.accounts == []
    assert clock.slept == [module.MIN_INTERVAL]


async def test_a_full_page_is_followed_by_older_operations(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(module, "PAGE_SIZE", 2)
    pages = iter([[operation(3, 300), operation(2, 200)], [operation(2, 200), operation(1, 100)]])
    pages_after = [[]]
    ends: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        ends.append(request.url.path.rsplit("/", 1)[1])
        return httpx.Response(200, json=next(pages, pages_after[0]))

    items = await make_client(handler).statement("acc", SINCE, UNTIL)

    assert sorted(item.id for item in items) == ["op1", "op2", "op3"]
    assert ends[1:] == ["200", "100"]


@pytest.mark.parametrize(
    ("response", "error"),
    [
        (httpx.Response(403), MonobankAuthError),
        (httpx.Response(500), MonobankError),
        (httpx.Response(429), MonobankError),
        (httpx.Response(200, text="<html>"), MonobankError),
        (httpx.Response(200, json={"errorDescription": "x"}), MonobankError),
    ],
)
async def test_errors_never_reveal_the_token(
    response: httpx.Response, error: type[MonobankError]
) -> None:
    with pytest.raises(error) as caught:
        await make_client(lambda request: response).statement("acc", SINCE, UNTIL)

    assert TOKEN not in "".join(traceback.format_exception(caught.value))


@pytest.mark.parametrize("values", [{"monobank_token": "x"}, {"monobank_telegram_id": 1}])
def test_both_settings_or_neither(values: dict[str, object]) -> None:
    with pytest.raises(ValueError, match="MONOBANK_TOKEN"):
        Settings(**values)

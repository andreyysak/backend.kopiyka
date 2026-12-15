from datetime import date
from decimal import Decimal

import httpx
import pytest

from app.rates.nbu import NbuClient, RatesError


def client(handler: httpx.MockTransport | None = None, **json: object) -> NbuClient:
    transport = handler or httpx.MockTransport(lambda request: httpx.Response(200, **json))
    return NbuClient(httpx.AsyncClient(transport=transport), url="https://nbu.test/exchange")


async def test_rates_are_read_per_currency_and_the_day_is_asked_for() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json=[
                {"r030": 840, "txt": "Долар США", "rate": 41.5, "cc": "USD"},
                {"r030": 978, "txt": "Євро", "rate": 48.1234, "cc": "eur"},
            ],
        )

    rates = await client(httpx.MockTransport(handler)).fetch(date(2026, 12, 15))

    assert rates == {"USD": Decimal("41.5"), "EUR": Decimal("48.1234")}
    assert seen[0].url.params["date"] == "20261215" and "json" in seen[0].url.params


async def test_a_broken_row_does_not_lose_the_others() -> None:
    rows = [
        {"cc": "USD", "rate": 41.5},
        {"cc": "EUR"},  # no rate
        {"cc": "XAU", "rate": "n/a"},
        {"cc": "PLN", "rate": 0},  # not a rate
        {"cc": "TOOLONG", "rate": 1},
        "junk",
    ]

    assert await client(json=rows).fetch(date(2026, 12, 15)) == {"USD": Decimal("41.5")}


async def test_nothing_published_is_an_empty_answer() -> None:
    assert await client(json=[]).fetch(date(2026, 12, 15)) == {}


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(500),
        httpx.Response(200, text="<html>maintenance</html>"),
        httpx.Response(200, json={"error": "no"}),
    ],
)
async def test_a_bad_answer_is_a_rates_error(response: httpx.Response) -> None:
    nbu = client(httpx.MockTransport(lambda request: response))

    with pytest.raises(RatesError):
        await nbu.fetch(date(2026, 12, 15))


async def test_a_network_failure_is_a_rates_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    with pytest.raises(RatesError):
        await client(httpx.MockTransport(handler)).fetch(date(2026, 12, 15))

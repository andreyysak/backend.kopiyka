"""Read-only client of the personal monobank API: https://api.monobank.ua/docs/"""

import asyncio
import time
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError
from pydantic.alias_generators import to_camel

BASE_URL = "https://api.monobank.ua"
# Each function may be called once in 60 seconds; a second on top for clock differences
MIN_INTERVAL = 61.0
MAX_STATEMENT_PERIOD = timedelta(days=31, hours=1)
# Not in the documentation; third-party clients report it, so a full page is followed up
PAGE_SIZE = 500
ATTEMPTS = 3


class MonobankError(Exception):
    """The request failed. The message never contains the token."""


class MonobankAuthError(MonobankError):
    """The token is wrong or revoked."""


class _Model(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class Account(_Model):
    id: str
    currency_code: int  # ISO 4217 numeric
    type: str | None = None
    iban: str | None = None


class Jar(_Model):
    id: str
    title: str = ""


class ClientInfo(_Model):
    accounts: list[Account] = Field(default_factory=list)
    jars: list[Jar] = Field(default_factory=list)


class StatementItem(_Model):
    id: str
    time: int  # Unix seconds
    description: str = ""
    mcc: int = 0
    hold: bool = False
    amount: int  # minor units of the account currency; negative is money leaving
    operation_amount: int  # minor units of the currency the purchase was made in
    comment: str | None = None
    receipt_id: str | None = None
    counter_iban: str | None = None


class MonobankClient:
    def __init__(
        self,
        token: SecretStr,
        http: httpx.AsyncClient,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._token = token
        self._http = http
        self._sleep = sleep
        self._clock = clock
        self._not_before: dict[str, float] = {}  # per API function

    async def client_info(self) -> ClientInfo:
        data = await self._get("client-info", "/personal/client-info")
        try:
            return ClientInfo.model_validate(data)
        except ValidationError as exc:
            raise MonobankError("unexpected client-info format") from exc

    async def statement(
        self, account_id: str, since: datetime, until: datetime
    ) -> list[StatementItem]:
        """All operations of one account. The period must not exceed `MAX_STATEMENT_PERIOD`."""
        items: dict[str, StatementItem] = {}
        start, end = int(since.timestamp()), int(until.timestamp())
        while True:
            data = await self._get("statement", f"/personal/statement/{account_id}/{start}/{end}")
            try:
                page = [StatementItem.model_validate(item) for item in data]
            except (ValidationError, TypeError) as exc:
                raise MonobankError("unexpected statement format") from exc
            seen = len(items)
            items.update({item.id: item for item in page})
            if len(page) < PAGE_SIZE or len(items) == seen:
                return list(items.values())
            end = min(item.time for item in page)  # older operations did not fit

    async def _get(self, function: str, path: str) -> Any:
        for attempt in range(1, ATTEMPTS + 1):
            if (wait := self._not_before.get(function, 0) - self._clock()) > 0:
                await self._sleep(wait)
            self._not_before[function] = self._clock() + MIN_INTERVAL
            try:
                response = await self._http.get(
                    BASE_URL + path, headers={"X-Token": self._token.get_secret_value()}
                )
            except httpx.HTTPError as exc:
                raise MonobankError(f"request failed: {type(exc).__name__}") from exc
            if response.status_code == httpx.codes.TOO_MANY_REQUESTS and attempt < ATTEMPTS:
                continue
            if response.status_code in (httpx.codes.UNAUTHORIZED, httpx.codes.FORBIDDEN):
                raise MonobankAuthError("monobank rejected the token")
            if response.status_code != httpx.codes.OK:
                raise MonobankError(f"monobank answered {response.status_code}")
            try:
                return response.json()
            except ValueError as exc:
                raise MonobankError("monobank sent invalid JSON") from exc
        raise AssertionError("unreachable")

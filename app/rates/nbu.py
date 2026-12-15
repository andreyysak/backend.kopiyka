"""Official rates of the National Bank of Ukraine: open, no key, hryvnias per unit."""

from datetime import date
from decimal import Decimal, InvalidOperation

import httpx

URL = "https://bank.gov.ua/NBUStatService/v1/statdirectory/exchange"


class RatesError(Exception):
    """The bank did not answer, or not with rates."""


class NbuClient:
    def __init__(self, http: httpx.AsyncClient, url: str = URL) -> None:
        self.http = http
        self.url = url

    async def fetch(self, day: date) -> dict[str, Decimal]:
        """Currency code -> hryvnias per unit on the day. Empty if nothing is published yet."""
        try:
            response = await self.http.get(
                self.url, params={"json": "", "date": day.strftime("%Y%m%d")}
            )
            response.raise_for_status()
            payload = response.json()
        except (httpx.HTTPError, ValueError) as error:
            raise RatesError(f"NBU request failed: {error}") from error
        if not isinstance(payload, list):
            raise RatesError("NBU answered with something other than a list")
        rates: dict[str, Decimal] = {}
        for row in payload:
            try:
                code, rate = str(row["cc"]).upper(), Decimal(str(row["rate"]))
            except (KeyError, TypeError, InvalidOperation):
                continue  # one broken row must not lose the others
            if len(code) == 3 and rate > 0:
                rates[code] = rate
        return rates

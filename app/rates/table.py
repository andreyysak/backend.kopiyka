"""Rates in memory and the arithmetic over them. No I/O here."""

from bisect import bisect_right
from collections import defaultdict
from collections.abc import Iterable
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

BASE = "UAH"  # every rate is hryvnias for one unit, so crossing two currencies goes through it


class RateTable:
    def __init__(self, rows: Iterable[tuple[date, str, Decimal]]) -> None:
        by_currency: dict[str, list[tuple[date, Decimal]]] = defaultdict(list)
        for day, currency, rate in rows:
            by_currency[currency].append((day, rate))
        self._days = {
            code: [day for day, _ in sorted(items)] for code, items in by_currency.items()
        }
        self._rates = {
            code: [rate for _, rate in sorted(items)] for code, items in by_currency.items()
        }

    def rate(self, currency: str, day: date) -> Decimal | None:
        """The rate of the day, else the last one before it, else the first one after it.

        A day the bank has not published yet (today, a weekend) takes the previous rate.
        """
        if currency == BASE:
            return Decimal(1)
        days = self._days.get(currency)
        if not days:
            return None
        index = bisect_right(days, day)
        return self._rates[currency][index - 1 if index else 0]

    def convert(self, amount: Decimal, source: str, target: str, day: date) -> Decimal | None:
        """None when a rate is missing: a wrong sum is worse than no sum."""
        if source == target:
            return amount
        source_rate, target_rate = self.rate(source, day), self.rate(target, day)
        if source_rate is None or target_rate is None:
            return None
        return (amount * source_rate / target_rate).quantize(Decimal("0.01"), ROUND_HALF_UP)

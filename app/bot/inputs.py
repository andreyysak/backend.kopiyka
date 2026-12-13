"""Parse what the user types in answer to the bot."""

import re
from datetime import datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

MAX_AMOUNT = Decimal("9999999999.99")
_CURRENCIES = {"ГРН": "UAH", "₴": "UAH", "€": "EUR", "$": "USD", "ZŁ": "PLN", "KČ": "CZK"}
_AMOUNT = re.compile(r"(\d+(?:\.\d{1,2})?)\s*([A-Z]{3}|ГРН|₴|€|\$|ZŁ|KČ)?")


def parse_amount(text: str) -> tuple[Decimal, str | None] | None:
    """ "1 250,40", "6.35 EUR", "80 грн" -> amount and currency, if one was given."""
    cleaned = text.strip().upper().replace("\xa0", "").replace(",", ".")
    cleaned = re.sub(r"(?<=\d) (?=\d{3})", "", cleaned)
    if not (match := _AMOUNT.fullmatch(cleaned)):
        return None
    amount = Decimal(match[1])
    if not 0 < amount <= MAX_AMOUNT:
        return None
    currency = match[2]
    return amount, _CURRENCIES.get(currency, currency) if currency else None


def parse_moment(text: str, timezone: str, previous: datetime) -> datetime | None:
    """ "07.12.2026" or "07.12.2026 14:32"; without a time the previous one is kept."""
    zone = ZoneInfo(timezone)
    for pattern in ("%d.%m.%Y %H:%M", "%d.%m.%Y"):
        try:
            moment = datetime.strptime(text.strip(), pattern)
        except ValueError:
            continue
        if pattern == "%d.%m.%Y":
            old = previous.astimezone(zone)
            moment = moment.replace(hour=old.hour, minute=old.minute)
        moment = moment.replace(tzinfo=zone)
        if moment.year < 2000 or moment > datetime.now(zone) + timedelta(days=1):
            return None
        return moment
    return None

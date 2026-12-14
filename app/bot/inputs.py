"""Parse what the user types in answer to the bot."""

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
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


# Only known words are a currency: in "250 gym" the second word is a note
_WORDS = {
    "UAH": ("uah", "грн", "гривень", "гривні", "гривня", "₴"),
    "EUR": ("eur", "євро", "€"),
    "USD": ("usd", "доларів", "долари", "долар", "$"),
    "PLN": ("pln", "zł", "злотих"),
    "CZK": ("czk", "kč", "крон"),
    "GBP": ("gbp", "£"),
}
_CURRENCY_OF = {word: code for code, words in _WORDS.items() for word in words}
_DAYS_AGO = {"сьогодні": 0, "вчора": 1, "позавчора": 2}
_DAY = rf"(?P<{{0}}>{'|'.join(_DAYS_AGO)}|\d{{{{1,2}}}}\.\d{{{{1,2}}}}\.\d{{{{4}}}})"
_CURRENCY = "|".join(sorted(map(re.escape, _CURRENCY_OF), key=len, reverse=True))
_QUICK = re.compile(
    rf"(?:{_DAY.format('before')}\s+)?"
    rf"(?P<sign>[$€£])?"
    rf"(?P<amount>\d{{1,3}}(?: \d{{3}})+(?:[.,]\d{{1,2}})?|\d+(?:[.,]\d{{1,2}})?)"
    rf"(?:\s*(?P<currency>{_CURRENCY})(?!\w))?"
    rf"(?=\s|$)"
    rf"(?P<note>.*?)"
    rf"(?:\s+{_DAY.format('after')})?",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class ParsedExpense:
    amount: Decimal
    currency: str | None = None
    note: str | None = None
    days_ago: int = 0
    day: date | None = None  # a date written in full


def parse_quick_expense(text: str) -> ParsedExpense | None:
    """ "250 кава", "45,5$ netflix", "вчора 300 таксі" -> an expense; None for other text."""
    cleaned = " ".join(text.split())
    if not (match := _QUICK.fullmatch(cleaned)):
        return None
    amount = Decimal(match["amount"].replace(" ", "").replace(",", "."))
    if not 0 < amount <= MAX_AMOUNT:
        return None
    currency = match["sign"] or match["currency"]
    when = (match["before"] or match["after"] or "").lower()
    day = None
    if "." in when:
        try:
            day = datetime.strptime(when, "%d.%m.%Y").date()
        except ValueError:
            return None
    return ParsedExpense(
        amount=amount,
        currency=_CURRENCY_OF[currency.lower()] if currency else None,
        note=match["note"].strip() or None,
        days_ago=_DAYS_AGO.get(when, 0),
        day=day,
    )

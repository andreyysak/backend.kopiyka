"""Receipt text (from OCR or a PDF) to data. Pure functions, keyword dictionaries, no AI.

OCR misreads single figures, most often the large total. So the total is not taken from one
line: the card payment, total and subtotal lines and the sum of items are compared.
"""

import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from app.receipts.extractors.base import ExtractedItem, ExtractedReceipt

CENT = Decimal("0.01")

# 1 234,56 | 6.35 | -0,50 ; not parts of dates (12.12.2026) or quantities (1,414)
_AMOUNT = re.compile(r"(?<![\d.,])(-\s?)?(\d{1,3}(?:[  ]\d{3})+|\d{1,7})[.,](\d{2})(?![\d]|[.,]\d)")
_QUANTITY = re.compile(r"(?<![\d.,])(\d{1,4}[.,]\d{3})(?!\d)")
_COUNT = re.compile(r"(?<![\d.,])(\d{1,3})\s*(?:KS|SZT|PCS|ШТ)\b")

# Matched against upper-case text with Latin accents removed
_CARD = re.compile(r"\bKARTA\b|KARTOU|KARTOI|\bC[IL]ASTKA\b|КАРТК|БЕЗГОТІВК|\bCARD\b")
_TOTAL = re.compile(
    r"\bNA .{0,2}HRADU|K .{0,2}HRADE|CELKOM|CELKEM|^\W*SPOLU\b|\bTOTAL\b|AMOUNT DUE|"
    r"\bSUMA\b|DO ZAPLATY|\bСУМА\b|ДО СПЛАТИ|ДО ОПЛАТИ|\bРАЗОМ\b|\bУСЬОГО\b|\bВСЬОГО\b|ИТОГО"
)
_SUBTOTAL = re.compile(r"MEDZI ?SUCET|MEZI ?SOUCET|SUB ?TOTAL|ПРОМІЖН")
_NOT_TOTAL = re.compile(r"DPH|PTU|\bVAT\b|\bTAX\b|ПДВ|ZAKLAD|MEDZI|SUB ?TOTAL|ЗНИЖК")
_END_OF_ITEMS = re.compile(r"ZAOKR|ОКРУГЛ|POCET POLO|SPRZEDAZ|^\W*(PREDAJ|SADZBA|PTU|ПДВ)\b")
# A screenshot of a bank payment: "-250.00 ₴"
_DEBIT = re.compile(r"^\W{0,3}[-−–]\s?\d[\d  ]*[.,]\d{2}\s*(₴|ГРН|UAH|€|EUR|ZL|KC|\$)")

_CURRENCIES = {
    "UAH": r"\bUAH\b|ГРН|₴",
    "EUR": r"\bEUR\b|€",
    "PLN": r"\bPLN\b|\d ?ZL\b",
    "CZK": r"\bCZK\b|\d ?KC\b",
    "USD": r"\bUSD\b|\d ?\$|\$ ?\d",
    "GBP": r"\bGBP\b|£",
}
# Used when no currency is printed
_COUNTRY_HINTS = {
    "EUR": r"IC ?DPH|\bSK\d{10}\b",
    "PLN": r"\bNIP\b|PARAGON",
    "UAH": r"ФІСКАЛЬНИЙ|\bПРРО\b|\bФОП\b|\bТОВ\b",
    "CZK": r"\bCZ\d{8,10}\b",
}
_TIMEZONES = {"UAH": "Europe/Kyiv", "EUR": "Europe/Bratislava", "PLN": "Europe/Warsaw"}
_TIMEZONES["CZK"] = "Europe/Prague"

_MERCHANTS = {
    "Lidl": r"\bLID[L\]I1|]",
    "COOP Jednota": r"C[O0]{2}P ?JEDNOTA",
    "Tesco": r"\bTESCO\b",
    "BILLA": r"\bBILLA\b",
    "Kaufland": r"KAUFLAND",
    "dm": r"DM DROGERIE",
    "Biedronka": r"BIEDRONKA|JERONIMO",
    "Żabka": r"\bZABKA\b",
    "Rossmann": r"ROSSMANN",
    "АТБ": r"\bАТБ\b",
    "Сільпо": r"СІЛЬПО",
    "Novus": r"\bNOVUS\b|НОВУС",
    "Ашан": r"\bАШАН\b",
    "WOG": r"\bWOG\b",
    "OKKO": r"\bOKKO\b|ОККО",
    "SOCAR": r"\bSOCAR\b",
    "Нова пошта": r"НОВА ПОШТА",
    "Rozetka": r"ROZETKA|РОЗЕТКА",
}
_COMPANY = re.compile(r"S\.? ?R\.? ?O\b|A\.S\.|SP\. Z|\bТОВ\b|\bФОП\b|\bLTD\b|GMBH")

_DATE = re.compile(
    r"(?<!\d)(?:(\d{4})-(\d{2})-(\d{2})|(\d{2})[-./](\d{2})[-./](\d{4}|\d{2}))"
    r"(?:[ ,]+(\d{1,2}):(\d{2})(?::(\d{2}))?)?(?!\d)"
)
_MAX_AGE = timedelta(days=366)


@dataclass(frozen=True, slots=True)
class ParsedText:
    receipt: ExtractedReceipt
    is_receipt: bool
    items_match_total: bool


def fold(text: str) -> str:
    """Upper case without Latin accents. Cyrillic letters like Й and Ї are kept."""
    folded = []
    for char in text.upper().replace("Ł", "L"):
        base = unicodedata.normalize("NFD", char)[0]
        folded.append(base if base.isascii() else char)
    return "".join(folded)


def amounts(line: str) -> list[Decimal]:
    found = []
    for sign, whole, cents in _AMOUNT.findall(line):
        value = Decimal(f"{re.sub(r'[^0-9]', '', whole)}.{cents}")
        found.append(-value if sign else value)
    return found


def parse(text: str, *, today: date | None = None) -> ParsedText:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    folded = [fold(line) for line in lines]
    currency = _currency(folded)
    purchased_at = _purchase_time(folded, currency)
    items = _items(lines, folded)
    total, support, items_match = _total(folded, items)

    confidence = 0.0
    if total is not None:
        confidence = 0.5 if support == 1 else 0.9
        if items:
            confidence = 1.0 if items_match and support > 1 else min(confidence, 0.7)
        today = today or date.today()
        stale = purchased_at and not today - _MAX_AGE <= purchased_at.date() <= today
        if stale or currency is None:
            confidence = min(confidence, 0.5)

    receipt = ExtractedReceipt(
        merchant=_merchant(lines, folded),
        purchased_at=purchased_at,
        total=total,
        currency=currency,
        items=items,
        confidence=confidence,
    )
    looks_like_receipt = total is not None and (purchased_at is not None or currency is not None)
    return ParsedText(receipt, looks_like_receipt, items_match)


def _currency(folded: list[str]) -> str | None:
    text = "\n".join(folded)
    counts = Counter({code: len(re.findall(rx, text)) for code, rx in _CURRENCIES.items()})
    code, count = counts.most_common(1)[0]
    if count:
        return code
    return next((code for code, rx in _COUNTRY_HINTS.items() if re.search(rx, text)), None)


def _purchase_time(folded: list[str], currency: str | None) -> datetime | None:
    """The first date with a time and a full year; anything less only if there is no such."""
    best: tuple[int, datetime] | None = None
    for line in folded:
        for match in _DATE.finditer(line):
            iso_year, iso_month, iso_day, day, month, year, hour, minute, second = match.groups()
            full_year = bool(iso_year) or len(year) == 4
            year = iso_year or (year if full_year else f"20{year}")
            try:
                moment = datetime(
                    int(year),
                    int(iso_month or month),
                    int(iso_day or day),
                    int(hour or 12),
                    int(minute or 0),
                    int(second or 0),
                )
            except ValueError:
                continue
            rank = 2 * full_year + (hour is not None)
            if best is None or rank > best[0]:
                best = rank, moment
    if best is None:
        return None
    # Without a known country the time stays naive: the user's timezone applies later
    zone = _TIMEZONES.get(currency or "")
    return best[1].replace(tzinfo=ZoneInfo(zone)) if zone else best[1]


def _items(lines: list[str], folded: list[str]) -> list[ExtractedItem]:
    # A bank screenshot lists no goods, only amounts such as the balance
    if any(_DEBIT.search(upper) for upper in folded):
        return []
    items: list[ExtractedItem] = []
    pending_name = ""
    for line, upper in zip(lines, folded, strict=True):
        if any(rx.search(upper) for rx in (_TOTAL, _SUBTOTAL, _CARD, _END_OF_ITEMS)):
            if items or amounts(line):
                break
            continue
        found = amounts(line)
        quantity = _QUANTITY.search(upper) or _COUNT.search(upper)
        # The name is what precedes the first figure that belongs to the price part
        starts = [m.start() for rx in (_QUANTITY, _COUNT, _AMOUNT) if (m := rx.search(upper))]
        name = _clean_name(line[: min(starts)] if starts else line)
        if not found:
            pending_name = name or pending_name
            continue
        name, pending_name = name or pending_name, ""
        total = found[-1]
        if not name or not total:
            continue
        count = Decimal(quantity.group(1).replace(",", ".")) if quantity else Decimal(1)
        unit = found[-2] if len(found) > 1 else None
        items.append(ExtractedItem(name=name[:255], quantity=count, unit_price=unit, total=total))
    return items


def _clean_name(text: str) -> str:
    """Drop the noise OCR puts around a name; a name has at least three letters."""
    words = text.strip(" |:;,.*-–—=_()[]{}<>\"'@#").split()
    while words and not any(char.isalpha() for char in words[0]):
        words.pop(0)
    # OCR specks before a name ("fe Kuracie") and the remains of a misread quantity after it
    while len(words) > 1 and len(words[0]) <= 2 and words[0].islower() and words[1][:1].isupper():
        words.pop(0)
    while words and words[-1].isdigit() and set(words[-1]) == {"0"}:
        words.pop()
    name = " ".join(words).strip(" |:;,.*-–—=_")
    return name if sum(char.isalpha() for char in name) >= 3 else ""


def _total(folded: list[str], items: list[ExtractedItem]) -> tuple[Decimal | None, int, bool]:
    """The value most sources agree on, how many agree, and whether the items add up to it."""
    seen: dict[str, list[Decimal]] = {"card": [], "total": [], "subtotal": [], "debit": []}
    for line in folded:
        positive = [value for value in amounts(line) if value > 0]
        if _DEBIT.search(line):
            seen["debit"] += [abs(value) for value in amounts(line)]
        if not positive:
            continue
        if _SUBTOTAL.search(line):
            seen["subtotal"].append(positive[-1])
        elif _CARD.search(line):
            seen["card"].append(positive[-1])
        # Two different figures on a "total" line mean a tax table, not the total
        elif _TOTAL.search(line) and not _NOT_TOTAL.search(line) and len(set(positive)) == 1:
            seen["total"].append(positive[-1])
    items_sum = sum((item.total for item in items), Decimal(0)).quantize(CENT)

    weights = {"card": 3.0, "debit": 3.0, "total": 2.5, "subtotal": 1.5}
    score: defaultdict[Decimal, float] = defaultdict(float)
    support: Counter[Decimal] = Counter()
    for source, values in seen.items():
        for value in set(values):
            score[value] += weights[source]
            support[value] += 1
    if items_sum > 0 and items_sum in score:
        score[items_sum] += 2.0
        support[items_sum] += 1
    if not score:
        return None, 0, False
    total = max(score, key=lambda value: score[value])
    return total, support[total], bool(items) and items_sum == total


def _merchant(lines: list[str], folded: list[str]) -> str | None:
    head = folded[:20]
    for name, pattern in _MERCHANTS.items():
        if any(re.search(pattern, line) for line in head):
            return name
    company = next(
        (line for line, upper in zip(lines, head, strict=False) if _COMPANY.search(upper)), None
    )
    return (_clean_name(company)[:255] or None) if company else None

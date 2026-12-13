"""Meaning of the text inside a receipt QR code, per country. Pure functions, no requests."""

import re
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal, InvalidOperation
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

from app.receipts.extractors.base import ExtractedReceipt

KYIV = ZoneInfo("Europe/Kyiv")
_SLOVAK_ONLINE = re.compile(r"O-[0-9A-F]{32}", re.IGNORECASE)
_AMOUNT = re.compile(r"\d{1,9}([.,]\d{1,2})?")


def parse_ukraine(text: str) -> ExtractedReceipt | None:
    """Tax service link: cabinet.tax.gov.ua/cashregs/check?date=&time=&id=&sm=&fn=(&mac=)"""
    url = urlsplit(text)
    if url.hostname != "cabinet.tax.gov.ua" or url.path.rstrip("/") != "/cashregs/check":
        return None
    query = {key: values[0].strip() for key, values in parse_qs(url.query).items()}
    number, register = query.get("id"), query.get("fn")
    if not number or not register:
        return None
    # A receipt number is unique only within its cash register
    fiscal_number = f"{register}-{number}"
    if len(fiscal_number) > 64:
        return None
    total = _amount(query.get("sm"))
    purchased_at = _kyiv_time(query.get("date"), query.get("time"))
    return ExtractedReceipt(
        fiscal_number=fiscal_number,
        total=total,
        purchased_at=purchased_at,
        currency="UAH",
        confidence=1.0 if total is not None and purchased_at else 0.5,
    )


def parse_slovakia(text: str) -> ExtractedReceipt | None:
    """An online receipt holds only its id: the rest is read from the paper by OCR."""
    if not _SLOVAK_ONLINE.fullmatch(text):
        return None
    return ExtractedReceipt(fiscal_number=text.upper(), currency="EUR", confidence=0.5)


FORMATS: tuple[Callable[[str], ExtractedReceipt | None], ...] = (parse_ukraine, parse_slovakia)


def parse_qr(text: str) -> ExtractedReceipt | None:
    text = text.strip()
    try:
        return next((found for parse in FORMATS if (found := parse(text))), None)
    except ValueError:  # e.g. a malformed URL
        return None


def _amount(value: str | None) -> Decimal | None:
    if not value or not _AMOUNT.fullmatch(value):
        return None
    try:
        amount = Decimal(value.replace(",", "."))
    except InvalidOperation:
        return None
    return amount.quantize(Decimal("0.01")) if amount > 0 else None


def _kyiv_time(date: str | None, clock: str | None) -> datetime | None:
    digits = re.sub(r"\D", "", clock or "")
    if not date or len(digits) not in (4, 6):
        return None
    try:
        moment = datetime.strptime(date.replace("-", "") + digits[:4], "%Y%m%d%H%M")
    except ValueError:
        return None
    return moment.replace(tzinfo=KYIV)

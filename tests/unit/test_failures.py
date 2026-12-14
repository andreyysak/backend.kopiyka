"""Broken answers from the bank and broken files from the user."""

import asyncio
import io
from datetime import timedelta
from typing import Any

import httpx
import pytesseract
import pytest
from PIL import Image

from app.monobank.client import MonobankAuthError, MonobankError
from app.monobank.sync import MonobankSync
from app.receipts.errors import RecognitionError
from app.receipts.extractors.ocr import OcrExtractor
from app.receipts.extractors.pdf import render_pages
from app.receipts.extractors.qr_formats import parse_qr
from tests.unit.test_monobank_client import SINCE, UNTIL, make_client


@pytest.mark.parametrize(
    ("response", "reason"),
    [
        (httpx.Response(200, json={"accounts": 5}), "unexpected"),
        (httpx.Response(200, content=b"<html>"), "invalid JSON"),
        (httpx.Response(500), "answered 500"),
    ],
)
async def test_unusable_bank_answer(response: httpx.Response, reason: str) -> None:
    client = make_client(lambda request: response)

    with pytest.raises(MonobankError, match=reason):
        await client.client_info()


@pytest.mark.parametrize("body", [[{"id": "x"}], 5])
async def test_unusable_statement(body: object) -> None:
    client = make_client(lambda request: httpx.Response(200, json=body))

    with pytest.raises(MonobankError, match="unexpected statement"):
        await client.statement("acc", SINCE, UNTIL)


async def test_unreachable_bank() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no network")

    with pytest.raises(MonobankError, match="ConnectError"):
        await make_client(handler).client_info()


async def test_sync_survives_failures_but_stops_on_a_rejected_token() -> None:
    sync = MonobankSync(None, None, owner_telegram_id=1, interval=timedelta(0))  # type: ignore[arg-type]
    outcomes: list[Exception] = [RuntimeError("database"), MonobankAuthError("token")]

    async def sync_once() -> int:
        raise outcomes.pop(0)

    sync.sync_once = sync_once  # type: ignore[method-assign]
    async with asyncio.timeout(1):
        await sync.run_forever()

    assert outcomes == []


@pytest.mark.parametrize("read", [render_pages, None])
async def test_damaged_pdf(read: Any) -> None:
    with pytest.raises(RecognitionError, match="broken_file"):
        if read:
            read(b"%PDF-1.7 nonsense", 1)
        else:
            await OcrExtractor("eng").extract(b"%PDF-1.7 nonsense", "application/pdf")


async def test_scanned_pdf_is_read_by_ocr(monkeypatch: pytest.MonkeyPatch) -> None:
    buffer = io.BytesIO()
    Image.new("RGB", (200, 300), "white").save(buffer, "PDF")  # a picture, no text layer
    text = "Lidl\nSUMA 6,35 EUR\nKARTA 6,35\n12.12.2026 10:00"
    monkeypatch.setattr(pytesseract, "image_to_string", lambda *args, **kwargs: text)

    found = await OcrExtractor("slk").extract(buffer.getvalue(), "application/pdf")

    assert found is not None and str(found.total) == "6.35"


async def test_tesseract_failure_is_not_mistaken_for_a_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def read(*args: Any, **kwargs: Any) -> str:
        raise pytesseract.TesseractError(1, "no language data")

    monkeypatch.setattr(pytesseract, "image_to_string", read)
    buffer = io.BytesIO()
    Image.new("RGB", (100, 100), "white").save(buffer, "PNG")

    with pytest.raises(pytesseract.TesseractError):
        await OcrExtractor("xxx").extract(buffer.getvalue(), "image/png")


@pytest.mark.parametrize(
    "text",
    [
        "https://cabinet.tax.gov.ua/cashregs/check?id=1",  # no cash register
        "https://cabinet.tax.gov.ua/cashregs/check?id=" + "9" * 70 + "&fn=1",
        "http://[broken",
    ],
)
def test_qr_that_cannot_be_used(text: str) -> None:
    assert parse_qr(text) is None


@pytest.mark.parametrize(
    ("query", "total", "has_time"),
    [
        ("sm=abc&date=20261301&time=1200", None, False),
        ("sm=0&date=20261212&time=12", None, False),
    ],
)
def test_qr_with_unreadable_values(query: str, total: None, has_time: bool) -> None:
    found = parse_qr(f"https://cabinet.tax.gov.ua/cashregs/check?id=1&fn=2&{query}")

    assert found is not None and found.total is total
    assert (found.purchased_at is not None) == has_time and found.confidence == 0.5

import io
from datetime import datetime
from decimal import Decimal

import pytest
import zxingcpp
from PIL import Image

from app.receipts.errors import RecognitionError
from app.receipts.extractors.qr import QrExtractor
from app.receipts.extractors.qr_formats import KYIV, parse_qr

# Synthetic values in the two real formats
UKRAINE = (
    "https://cabinet.tax.gov.ua/cashregs/check"
    "?mac=abc&date=20261212&time=1130&id=45&sm=780.00&fn=3000898168"
)
SLOVAKIA = "O-" + "0123456789ABCDEF" * 2


def qr_image(text: str) -> Image.Image:
    code = zxingcpp.create_barcode(text, zxingcpp.BarcodeFormat.QRCode)
    pixels = memoryview(code.to_image(scale=4, add_quiet_zones=True))
    height, width = pixels.shape
    symbol = Image.frombytes("L", (width, height), pixels.tobytes())
    page = Image.new("L", (symbol.width + 200, symbol.height + 400), "white")
    page.paste(symbol, (100, 300))  # as at the bottom of a receipt
    return page


def qr_file(text: str, fmt: str) -> bytes:
    buffer = io.BytesIO()
    qr_image(text).save(buffer, fmt)
    return buffer.getvalue()


def test_ukrainian_link() -> None:
    receipt = parse_qr(UKRAINE)

    assert receipt is not None
    assert (receipt.fiscal_number, receipt.total, receipt.currency, receipt.confidence) == (
        "3000898168-45",
        Decimal("780.00"),
        "UAH",
        1.0,
    )
    assert receipt.purchased_at == datetime(2026, 12, 12, 11, 30, tzinfo=KYIV)


@pytest.mark.parametrize("clock", ["11:30", "113045", "11:30:45"])
def test_time_variants(clock: str) -> None:
    receipt = parse_qr(UKRAINE.replace("1130", clock))
    assert receipt is not None and receipt.purchased_at is not None
    assert receipt.purchased_at.strftime("%H:%M") == "11:30"


@pytest.mark.parametrize(
    ("old", "new"), [("sm=780.00", "sm=abc"), ("date=20261212", "date=20261399")]
)
def test_unreadable_values_are_left_empty(old: str, new: str) -> None:
    receipt = parse_qr(UKRAINE.replace(old, new))
    assert receipt is not None and receipt.fiscal_number == "3000898168-45"
    assert receipt.confidence == 0.5


def test_slovak_id() -> None:
    receipt = parse_qr(f" {SLOVAKIA.lower()} ")
    assert receipt is not None
    assert (receipt.fiscal_number, receipt.currency, receipt.total) == (SLOVAKIA, "EUR", None)


@pytest.mark.parametrize(
    "text",
    [
        "https://example.com/cashregs/check?id=1&fn=2",
        "https://cabinet.tax.gov.ua.evil.example/cashregs/check?id=1&fn=2",
        "https://cabinet.tax.gov.ua/cashregs/check?sm=1",
        "O-123",
        "WIFI:S:home;P:pass;;",
        "http://[broken",
        "",
    ],
)
def test_other_codes_are_ignored(text: str) -> None:
    assert parse_qr(text) is None


@pytest.mark.parametrize(
    ("fmt", "mime_type"),
    [("PNG", "image/png"), ("JPEG", "image/jpeg"), ("PDF", "application/pdf")],
)
@pytest.mark.parametrize("text", [UKRAINE, SLOVAKIA])
async def test_reads_images_and_pdf(fmt: str, mime_type: str, text: str) -> None:
    assert await QrExtractor().extract(qr_file(text, fmt), mime_type) == parse_qr(text)


async def test_no_qr_or_unknown_qr_is_not_an_error() -> None:
    blank = io.BytesIO()
    Image.new("L", (200, 300), "white").save(blank, "PNG")

    assert await QrExtractor().extract(blank.getvalue(), "image/png") is None
    assert await QrExtractor().extract(qr_file("hello", "PNG"), "image/png") is None


@pytest.mark.parametrize("mime_type", ["image/png", "application/pdf"])
async def test_broken_file(mime_type: str) -> None:
    with pytest.raises(RecognitionError):
        await QrExtractor().extract(b"%PDF-1.7 broken", mime_type)

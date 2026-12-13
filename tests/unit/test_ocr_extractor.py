import io
from collections.abc import Iterator
from pathlib import Path

import pytesseract
import pytest
from PIL import Image, ImageDraw

from app.receipts.errors import RecognitionError, TransientError
from app.receipts.extractors.ocr import OcrExtractor
from app.receipts.preprocess import paper_box, prepare_for_ocr

FIXTURES = Path(__file__).parents[1] / "fixtures" / "receipts"


def png(size: tuple[int, int] = (300, 500)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, "white").save(buffer, "PNG")
    return buffer.getvalue()


def text_pdf(lines: list[str]) -> bytes:
    """A minimal one-page PDF with a text layer (ASCII only)."""
    content = "BT /F1 10 Tf 12 TL 20 700 Td " + " ".join(f"({line}) '" for line in lines) + " ET"
    objects = [
        "<</Type/Catalog/Pages 2 0 R>>",
        "<</Type/Pages/Kids[3 0 R]/Count 1>>",
        "<</Type/Page/Parent 2 0 R/MediaBox[0 0 300 800]/Contents 4 0 R"
        "/Resources<</Font<</F1 5 0 R>>>>>>",
        f"<</Length {len(content)}>>stream\n{content}\nendstream",
        "<</Type/Font/Subtype/Type1/BaseFont/Courier>>",
    ]
    body, offsets = "%PDF-1.4\n", []
    for number, obj in enumerate(objects, 1):
        offsets.append(len(body))
        body += f"{number} 0 obj{obj}endobj\n"
    table = "".join(f"{offset:010} 00000 n \n" for offset in offsets)
    return (
        f"{body}xref\n0 6\n0000000000 65535 f \n{table}"
        f"trailer<</Size 6/Root 1 0 R>>\nstartxref\n{len(body)}\n%%EOF\n"
    ).encode()


def fake_tesseract(monkeypatch: pytest.MonkeyPatch, texts: Iterator[str]) -> list[str]:
    calls: list[str] = []

    def read(image: Image.Image, *, lang: str, config: str, timeout: int) -> str:
        calls.append(config)
        return next(texts, "")

    monkeypatch.setattr(pytesseract, "image_to_string", read)
    return calls


async def test_the_most_consistent_pass_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    good = (FIXTURES / "sk_coop_1.txt").read_text()
    calls = fake_tesseract(monkeypatch, iter(["noise", good]))

    receipt = await OcrExtractor("slk").extract(png(), "image/png")

    assert receipt is not None and str(receipt.total) == "23.22"
    assert receipt.raw_text == good
    assert len(calls) == 2  # stops once everything adds up


async def test_not_a_receipt_gives_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_tesseract(monkeypatch, iter([]))

    assert await OcrExtractor("slk").extract(png(), "image/png") is None
    assert len(calls) == 4  # every way of preparing the picture was tried


async def test_pdf_text_layer_needs_no_ocr(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_tesseract(monkeypatch, iter([]))
    pdf = text_pdf(["SHOP LTD", "Tea 2.50", "Cake 4.00", "TOTAL 6.50 EUR", "2026-12-12 10:00"])

    receipt = await OcrExtractor("eng").extract(pdf, "application/pdf")

    assert receipt is not None and (str(receipt.total), receipt.currency) == ("6.50", "EUR")
    assert [item.name for item in receipt.items] == ["Tea", "Cake"]
    assert calls == []


async def test_timeout_is_worth_a_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    def hang(*args: object, **kwargs: object) -> str:
        raise RuntimeError("Tesseract process timeout")

    monkeypatch.setattr(pytesseract, "image_to_string", hang)
    with pytest.raises(TransientError):
        await OcrExtractor("eng").extract(png(), "image/png")


async def test_broken_image() -> None:
    with pytest.raises(RecognitionError):
        await OcrExtractor("eng").extract(b"\x89PNG broken", "image/png")


def test_paper_is_found_on_a_dark_table() -> None:
    photo = Image.new("L", (900, 1200), 40)
    draw = ImageDraw.Draw(photo)
    draw.rectangle((300, 100, 700, 1100), fill=220)  # the receipt
    draw.rectangle((0, 0, 100, 150), fill=230)  # something else shiny

    box = paper_box(photo)

    assert box is not None
    assert all(abs(got - want) <= 20 for got, want in zip(box, (300, 100, 700, 1100), strict=True))
    assert prepare_for_ocr(photo).width == 1800


def test_small_bright_spots_are_not_paper() -> None:
    photo = Image.new("L", (900, 1200), 40)
    ImageDraw.Draw(photo).rectangle((10, 10, 60, 60), fill=230)

    assert paper_box(photo) is None

"""Rare paths of small modules: each test names the situation it covers."""

from datetime import date
from typing import Any

import httpx
import pypdfium2 as pdfium
import pytest
from PIL import Image
from pydantic import SecretStr, ValidationError
from starlette.types import Message as AsgiMessage

from app.api.middleware import RequestContextMiddleware
from app.core import telegram_auth
from app.core.config import Settings
from app.monobank.client import MonobankClient, MonobankError
from app.receipts import parser
from app.receipts.errors import RecognitionError
from app.receipts.extractors import ocr, pdf, qr
from app.receipts.extractors.qr_formats import parse_qr
from app.receipts.preprocess import paper_box, prepare_for_ocr

TOKEN = "123456:test-token"


# --- middleware, config, signatures


async def test_middleware_passes_other_protocols_through() -> None:
    seen: list[str] = []

    async def app(scope: Any, receive: Any, send: Any) -> None:
        seen.append(scope["type"])

    async def receive() -> AsgiMessage:
        return {"type": "lifespan.startup"}

    async def send(message: AsgiMessage) -> None: ...

    await RequestContextMiddleware(app)({"type": "lifespan"}, receive, send)

    assert seen == ["lifespan"]


def test_a_database_url_must_use_asyncpg() -> None:
    with pytest.raises(ValidationError, match="asyncpg"):
        Settings(
            _env_file=None,
            database_url="postgresql://localhost/db",
            bot_token="1:x",
            jwt_secret="x" * 32,
        )


@pytest.mark.parametrize(
    "fields",
    [{"id": "1"}, {"id": "1", "auth_date": "yesterday"}, {"id": "1", "auth_date": "9" * 30}],
    ids=["no date", "not a number", "out of range"],
)
def test_a_signed_login_needs_a_readable_date(fields: dict[str, str]) -> None:
    signature = telegram_auth.sign(fields, TOKEN)

    assert telegram_auth.is_valid(fields, signature, TOKEN) is False


# --- monobank


def monobank(responses: list[httpx.Response]) -> MonobankClient:
    queue = iter(responses)
    transport = httpx.MockTransport(lambda request: next(queue))
    return MonobankClient(
        SecretStr("token"),
        httpx.AsyncClient(transport=transport),
        sleep=lambda seconds: _nothing(),
        clock=lambda: 0.0,
    )


async def _nothing() -> None: ...


async def test_the_bank_throttling_twice_gives_up() -> None:
    client = monobank([httpx.Response(429)] * 5)

    with pytest.raises(MonobankError, match="429"):
        await client.client_info()


# --- PDF and QR


class BrokenDocument:
    def __len__(self) -> int:
        raise pdfium.PdfiumError("damaged")

    def __getitem__(self, number: int) -> Any:
        raise pdfium.PdfiumError("damaged")

    def close(self) -> None: ...


def test_a_pdf_that_breaks_while_rendering(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pdf.pdfium, "PdfDocument", lambda data: BrokenDocument())

    with pytest.raises(RecognitionError) as error:
        pdf.render_pages(b"%PDF", 1)

    assert error.value.code == "broken_file"


def test_a_pdf_that_breaks_while_its_text_is_read(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ocr.pdfium, "PdfDocument", lambda data: BrokenDocument())

    with pytest.raises(RecognitionError) as error:
        ocr._text_layer(b"%PDF")

    assert error.value.code == "broken_file"


def test_an_enlarged_second_look_is_skipped_for_a_huge_picture(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(qr, "MAX_PAGE_PIXELS", 100)
    blank = Image.new("L", (60, 60), "white")  # no code, and too big to enlarge

    assert list(qr._qr_texts(blank)) == []


def test_a_receipt_qr_with_a_zero_amount_has_no_total() -> None:
    zero = (
        "https://cabinet.tax.gov.ua/cashregs/check"
        "?mac=abc&date=20261212&time=1130&id=45&sm=0.00&fn=3000898168"
    )

    found = parse_qr(zero)

    assert found is None or found.total is None


# --- parser


def test_an_impossible_date_is_ignored() -> None:
    text = "Магазин\nДата 31.02.2026 12:30\nХліб 25,00\nСУМА 25,00\n"

    assert parser.parse(text, today=date(2026, 12, 15)).receipt.purchased_at is None


def test_a_total_line_before_any_goods_is_skipped() -> None:
    text = "Магазин\nСУМА\nХліб 25,00\nСУМА 25,00\n"

    found = parser.parse(text, today=date(2026, 12, 15)).receipt

    assert [item.name for item in found.items] == ["Хліб"]


def test_a_line_with_a_zero_price_is_not_goods() -> None:
    text = "Магазин\nПакет 0,00\nХліб 25,00\nСУМА 25,00\n"

    found = parser.parse(text, today=date(2026, 12, 15)).receipt

    assert [item.name for item in found.items] == ["Хліб"]


# --- pictures


def test_a_picture_without_a_sheet_is_used_whole() -> None:
    dark = Image.new("L", (200, 300), 10)

    assert paper_box(dark) is None
    assert prepare_for_ocr(dark.convert("RGB")).size[0] > 0


def test_a_picture_of_the_right_width_is_not_resized() -> None:
    image = Image.new("RGB", (1800, 400), "white")

    prepared = prepare_for_ocr(image)

    assert prepared.size == (1800, 400)


def test_the_largest_bright_area_wins_over_a_smaller_one_found_later() -> None:
    sheet = Image.new("L", (400, 400), 0)
    sheet.paste(255, (20, 20, 300, 300))  # the big one comes first when scanning
    sheet.paste(255, (320, 330, 380, 390))

    box = paper_box(sheet)

    assert box is not None and box[0] < 60 and box[2] > 250

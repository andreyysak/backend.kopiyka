"""Text of a receipt by local means: the PDF text layer, otherwise Tesseract."""

import asyncio
import io
from collections.abc import Iterator

import pypdfium2 as pdfium
import pytesseract
from PIL import Image, ImageFilter, ImageOps

from app.receipts import parser
from app.receipts.errors import RecognitionError, TransientError
from app.receipts.extractors.base import ExtractedReceipt
from app.receipts.extractors.pdf import pdfium_lock, render_pages
from app.receipts.preprocess import prepare_for_ocr

OCR_TIMEOUT = 45  # seconds per pass
MAX_PDF_PAGES = 3
_MIN_TEXT_LAYER = 40  # fewer characters means a scan


class OcrExtractor:
    name = "ocr"

    def __init__(self, languages: str, tesseract_cmd: str = "tesseract") -> None:
        self.languages = languages
        pytesseract.pytesseract.tesseract_cmd = tesseract_cmd

    async def extract(self, file: bytes, mime_type: str) -> ExtractedReceipt | None:
        return await asyncio.to_thread(self._extract, file, mime_type)

    def _extract(self, file: bytes, mime_type: str) -> ExtractedReceipt | None:
        if mime_type == "application/pdf":
            text = _text_layer(file)
            if len(text.strip()) >= _MIN_TEXT_LAYER:
                return _result(parser.parse(text), text)
            pages = render_pages(file, MAX_PDF_PAGES)
            text = "\n".join(self._read(page, 4) for page in pages)
            return _result(parser.parse(text), text)
        return self._best_of_passes(_open(file))

    def _best_of_passes(self, image: Image.Image) -> ExtractedReceipt | None:
        """Each way of preparing the picture misreads different figures: keep the best one."""
        results: list[tuple[parser.ParsedText, str]] = []
        for picture, mode in _passes(image):
            text = self._read(picture, mode)
            parsed = parser.parse(text)
            results.append((parsed, text))
            if parsed.items_match_total and parsed.receipt.confidence == 1.0:
                break
        results.sort(key=lambda result: _quality(result[0]), reverse=True)
        best, text = results[0]
        # A field the best pass missed may have been read by another one
        for field in ("merchant", "purchased_at", "currency"):
            if getattr(best.receipt, field) is None:
                value = next(
                    (v for p, _ in results if (v := getattr(p.receipt, field)) is not None), None
                )
                setattr(best.receipt, field, value)
        return _result(best, text)

    def _read(self, image: Image.Image, mode: int) -> str:
        try:
            text: str = pytesseract.image_to_string(
                image, lang=self.languages, config=f"--psm {mode}", timeout=OCR_TIMEOUT
            )
        except pytesseract.TesseractError:
            raise
        except RuntimeError as exc:  # pytesseract reports its timeout this way
            raise TransientError("OCR timed out") from exc
        return text


def _passes(image: Image.Image) -> Iterator[tuple[Image.Image, int]]:
    """(picture, Tesseract page segmentation mode), the most promising first."""
    prepared = prepare_for_ocr(image)
    yield prepared, 4
    yield prepared.filter(ImageFilter.UnsharpMask(2, 120)), 4
    yield prepared, 6
    # Screenshots need no paper search or light correction, which can only harm them
    yield image.convert("L"), 4


def _quality(parsed: parser.ParsedText) -> tuple[float, bool, int, bool]:
    receipt = parsed.receipt
    return (
        receipt.confidence,
        parsed.items_match_total,
        len(receipt.items),
        receipt.purchased_at is not None,
    )


def _result(parsed: parser.ParsedText, text: str) -> ExtractedReceipt | None:
    """None when the text is not a receipt at all."""
    if not parsed.is_receipt:
        return None
    return parsed.receipt.model_copy(update={"raw_text": text})


def _open(file: bytes) -> Image.Image:
    try:
        with Image.open(io.BytesIO(file)) as image:
            return ImageOps.exif_transpose(image).convert("RGB")
    except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise RecognitionError("broken_file") from exc


def _text_layer(file: bytes) -> str:
    with pdfium_lock:
        try:
            document = pdfium.PdfDocument(file)
        except pdfium.PdfiumError as exc:
            raise RecognitionError("broken_file") from exc
        try:
            pages = min(len(document), MAX_PDF_PAGES)
            return "\n".join(document[n].get_textpage().get_text_range() for n in range(pages))
        except pdfium.PdfiumError as exc:
            raise RecognitionError("broken_file") from exc
        finally:
            document.close()

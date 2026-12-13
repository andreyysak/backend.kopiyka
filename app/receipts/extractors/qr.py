"""Read receipt QR codes locally with zxing-cpp."""

import asyncio
import io
import threading
from collections.abc import Iterator

import pypdfium2 as pdfium
import zxingcpp
from PIL import Image, ImageOps

from app.receipts.errors import RecognitionError
from app.receipts.extractors.base import ExtractedReceipt
from app.receipts.extractors.qr_formats import parse_qr

PDF_DPI = 200
MAX_PDF_PIXELS = 24_000_000  # a huge page must not exhaust memory
_pdfium_lock = threading.Lock()
_QR_ONLY = zxingcpp.BarcodeFormats(zxingcpp.BarcodeFormat.QRCode)


class QrExtractor:
    name = "qr"

    async def extract(self, file: bytes, mime_type: str) -> ExtractedReceipt | None:
        return await asyncio.to_thread(self._extract, file, mime_type)

    def _extract(self, file: bytes, mime_type: str) -> ExtractedReceipt | None:
        image = _first_page(file) if mime_type == "application/pdf" else _open(file)
        return next((found for text in _qr_texts(image) if (found := parse_qr(text))), None)


def _qr_texts(image: Image.Image) -> Iterator[str]:
    """Every QR code on the picture; a second, enlarged pass helps with small dense ones."""
    for scale in (1, 2):
        if scale > 1:
            if image.width * image.height * scale**2 > MAX_PDF_PIXELS * 2:
                return
            image = image.resize((image.width * scale, image.height * scale))
        codes = zxingcpp.read_barcodes(image, formats=_QR_ONLY)
        if codes:
            yield from (code.text for code in codes)
            return


def _open(file: bytes) -> Image.Image:
    try:
        with Image.open(io.BytesIO(file)) as image:
            return ImageOps.exif_transpose(image).convert("L")
    except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise RecognitionError("broken_file") from exc


def _first_page(file: bytes) -> Image.Image:
    # pdfium is not thread-safe
    with _pdfium_lock:
        try:
            document = pdfium.PdfDocument(file)
        except pdfium.PdfiumError as exc:  # damaged or password protected
            raise RecognitionError("broken_file") from exc
        try:
            page = document[0]
            width, height = page.get_size()  # in points, 72 per inch
            scale = min(PDF_DPI / 72, (MAX_PDF_PIXELS / max(width * height, 1)) ** 0.5)
            image: Image.Image = page.render(scale=scale, grayscale=True).to_pil()
            return image.convert("L")
        except pdfium.PdfiumError as exc:
            raise RecognitionError("broken_file") from exc
        finally:
            document.close()

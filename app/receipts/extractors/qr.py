"""Read receipt QR codes locally with zxing-cpp."""

import asyncio
import io
from collections.abc import Iterator

import zxingcpp
from PIL import Image, ImageOps

from app.receipts.errors import RecognitionError
from app.receipts.extractors.base import ExtractedReceipt
from app.receipts.extractors.pdf import MAX_PAGE_PIXELS, render_pages
from app.receipts.extractors.qr_formats import parse_qr

_QR_ONLY = zxingcpp.BarcodeFormats(zxingcpp.BarcodeFormat.QRCode)


class QrExtractor:
    name = "qr"

    async def extract(self, file: bytes, mime_type: str) -> ExtractedReceipt | None:
        return await asyncio.to_thread(self._extract, file, mime_type)

    def _extract(self, file: bytes, mime_type: str) -> ExtractedReceipt | None:
        image = render_pages(file, 1)[0] if mime_type == "application/pdf" else _open(file)
        return next((found for text in _qr_texts(image) if (found := parse_qr(text))), None)


def _qr_texts(image: Image.Image) -> Iterator[str]:
    """Every QR code on the picture; a second, enlarged pass helps with small dense ones."""
    for scale in (1, 2):
        if scale > 1:
            if image.width * image.height * scale**2 > MAX_PAGE_PIXELS * 2:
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

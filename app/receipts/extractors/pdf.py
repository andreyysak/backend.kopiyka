"""Rasterising PDF pages, shared by the extractors."""

import threading

import pypdfium2 as pdfium
from PIL import Image

from app.receipts.errors import RecognitionError

PDF_DPI = 200
MAX_PAGE_PIXELS = 24_000_000  # a huge page must not exhaust memory
pdfium_lock = threading.Lock()  # pdfium is not thread-safe


def render_pages(file: bytes, limit: int) -> list[Image.Image]:
    """Grayscale pictures of the first `limit` pages."""
    with pdfium_lock:
        try:
            document = pdfium.PdfDocument(file)
        except pdfium.PdfiumError as exc:  # damaged or password protected
            raise RecognitionError("broken_file") from exc
        try:
            images = []
            for number in range(min(len(document), limit)):
                page = document[number]
                width, height = page.get_size()  # in points, 72 per inch
                scale = min(PDF_DPI / 72, (MAX_PAGE_PIXELS / max(width * height, 1)) ** 0.5)
                image: Image.Image = page.render(scale=scale, grayscale=True).to_pil()
                images.append(image.convert("L"))
            return images
        except pdfium.PdfiumError as exc:
            raise RecognitionError("broken_file") from exc
        finally:
            document.close()

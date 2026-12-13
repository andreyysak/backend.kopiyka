"""Check an uploaded file by its content and bring images to a form OCR can read.

CPU-bound and synchronous: call through `asyncio.to_thread`.
"""

import io
import math
from dataclasses import dataclass

import filetype
from PIL import Image, ImageOps
from pillow_heif import register_heif_opener

from app.core.exceptions import ValidationError

register_heif_opener()

EXTENSIONS = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "image/heic": "heic",
    "application/pdf": "pdf",
}
# Text size follows the width, so limit the short side: long receipts keep their length
MAX_SHORT_SIDE = 2000
MAX_STORED_PIXELS = 24_000_000
# Anything larger is not a receipt photo and would only exhaust memory
MAX_INPUT_PIXELS = 80_000_000


@dataclass(frozen=True, slots=True)
class PreparedFile:
    data: bytes
    mime_type: str

    @property
    def extension(self) -> str:
        return EXTENSIONS[self.mime_type]


def prepare(data: bytes) -> PreparedFile:
    """The bytes to store. The type comes from the content, never from the file name."""
    mime_type = filetype.guess_mime(data)
    if mime_type not in EXTENSIONS:
        raise ValidationError(
            "Підтримуються лише фото (JPEG, PNG, WebP, HEIC) та PDF",
            code="unsupported_file_type",
        )
    if mime_type == "application/pdf":
        return PreparedFile(data, mime_type)
    return _prepare_image(data, mime_type)


def _prepare_image(data: bytes, mime_type: str) -> PreparedFile:
    try:
        with Image.open(io.BytesIO(data)) as image:
            width, height = image.size  # from the header, nothing is decoded yet
            if width * height > MAX_INPUT_PIXELS:
                raise ValidationError("Зображення завелике", code="image_too_large")
            image.load()  # reject broken files now, not in the worker
            scale = min(
                1.0,
                MAX_SHORT_SIDE / min(width, height),
                math.sqrt(MAX_STORED_PIXELS / (width * height)),
            )
            # Keep the original bytes when possible: re-encoding only loses detail
            if scale == 1.0 and mime_type != "image/heic":
                return PreparedFile(data, mime_type)
            return PreparedFile(_to_jpeg(image, scale), "image/jpeg")
    except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValidationError("Не вдалося прочитати зображення", code="broken_file") from exc


def _to_jpeg(image: Image.Image, scale: float) -> bytes:
    upright = ImageOps.exif_transpose(image)  # the rotation tag is lost on re-encoding
    if upright.has_transparency_data:
        layer = upright.convert("RGBA")
        upright = Image.alpha_composite(Image.new("RGBA", layer.size, "white"), layer)
    upright = upright.convert("RGB")
    if scale < 1.0:
        size = (round(upright.width * scale), round(upright.height * scale))
        upright = upright.resize(size, Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    upright.save(buffer, "JPEG", quality=92)
    return buffer.getvalue()

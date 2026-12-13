"""Small generated files of every kind a user can send."""

import io

from PIL import Image
from pillow_heif import register_heif_opener

register_heif_opener()


def image_bytes(fmt: str = "JPEG", size: tuple[int, int] = (60, 90), mode: str = "RGB") -> bytes:
    buffer = io.BytesIO()
    Image.new(mode, size, "white").save(buffer, fmt)
    return buffer.getvalue()


PDF = b"%PDF-1.7\n1 0 obj <<>> endobj\ntrailer <<>>\n%%EOF\n"

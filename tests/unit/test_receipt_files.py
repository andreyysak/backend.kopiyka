import io

import pytest
from PIL import Image

from app.core.exceptions import ValidationError
from app.receipts import files
from tests.images import PDF, image_bytes


@pytest.mark.parametrize(
    ("data", "mime_type"),
    [
        (image_bytes("JPEG"), "image/jpeg"),
        (image_bytes("PNG"), "image/png"),
        (image_bytes("WEBP"), "image/webp"),
        (PDF, "application/pdf"),
    ],
)
def test_supported_files_are_stored_as_sent(data: bytes, mime_type: str) -> None:
    assert files.prepare(data) == files.PreparedFile(data, mime_type)


def test_heic_becomes_jpeg() -> None:
    prepared = files.prepare(image_bytes("HEIF"))

    assert (prepared.mime_type, prepared.extension) == ("image/jpeg", "jpg")
    assert Image.open(io.BytesIO(prepared.data)).size == (60, 90)


@pytest.mark.parametrize(
    ("size", "expected"),
    [
        ((3000, 4000), (2000, 2667)),  # a large photo
        ((1200, 9000), (1200, 9000)),  # a long receipt keeps every pixel
        ((3000, 12000), (2000, 8000)),
    ],
)
def test_large_images_are_downscaled(size: tuple[int, int], expected: tuple[int, int]) -> None:
    prepared = files.prepare(image_bytes("PNG", size, mode="L"))

    assert Image.open(io.BytesIO(prepared.data)).size == expected


def test_transparency_becomes_white() -> None:
    buffer = io.BytesIO()
    Image.new("RGBA", (2100, 2100), (0, 0, 0, 0)).save(buffer, "PNG")

    prepared = files.prepare(buffer.getvalue())

    assert Image.open(io.BytesIO(prepared.data)).getpixel((0, 0)) == (255, 255, 255)


@pytest.mark.parametrize("data", [b"", b"just text", b"GIF89a" + bytes(20), b"PK\x03\x04" * 8])
def test_unsupported_type(data: bytes) -> None:
    with pytest.raises(ValidationError) as error:
        files.prepare(data)
    assert error.value.code == "unsupported_file_type"


def test_broken_image() -> None:
    with pytest.raises(ValidationError) as error:
        files.prepare(image_bytes("JPEG", (500, 500))[:200])
    assert error.value.code == "broken_file"


def test_pixel_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(files, "MAX_INPUT_PIXELS", 100)
    with pytest.raises(ValidationError) as error:
        files.prepare(image_bytes())
    assert error.value.code == "image_too_large"

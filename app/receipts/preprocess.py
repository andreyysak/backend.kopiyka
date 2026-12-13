"""Make a phone photo of a paper receipt readable for Tesseract: upright, cropped, evenly lit.

CPU-bound and synchronous.
"""

from collections import deque

from PIL import Image, ImageFilter, ImageMath, ImageOps

TARGET_WIDTH = 1800
MAX_PIXELS = 24_000_000
_ANALYSIS_SIDE = 320
# The paper must be a sizeable part of the picture, otherwise the guess is not trusted
_MIN_PAPER_SHARE = 0.12
_MARGIN = 0.01


def prepare_for_ocr(image: Image.Image) -> Image.Image:
    gray = ImageOps.exif_transpose(image).convert("L")
    if box := paper_box(gray):
        gray = gray.crop(box)
    scale = min(TARGET_WIDTH / gray.width, (MAX_PIXELS / (gray.width * gray.height)) ** 0.5)
    if scale > 1.05 or scale < 0.95:
        size = (round(gray.width * scale), round(gray.height * scale))
        gray = gray.resize(size, Image.Resampling.LANCZOS)
    return _even_light(gray)


def paper_box(gray: Image.Image) -> tuple[int, int, int, int] | None:
    """Bounding box of the largest bright area, if it looks like a sheet on a darker surface."""
    small = gray.copy()
    small.thumbnail((_ANALYSIS_SIDE, _ANALYSIS_SIDE))
    threshold = _otsu(small.histogram())
    # Opening removes specks and thin bridges to other bright things
    mask = small.point(lambda value: 255 if value > threshold else 0)
    mask = mask.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.MaxFilter(3))
    found = _largest_area(mask)
    if found is None:
        return None
    size, (left, top, right, bottom) = found
    if size < _MIN_PAPER_SHARE * mask.width * mask.height:
        return None
    ratio_x, ratio_y = gray.width / mask.width, gray.height / mask.height
    margin_x, margin_y = gray.width * _MARGIN, gray.height * _MARGIN
    return (
        max(0, int(left * ratio_x - margin_x)),
        max(0, int(top * ratio_y - margin_y)),
        min(gray.width, int((right + 1) * ratio_x + margin_x)),
        min(gray.height, int((bottom + 1) * ratio_y + margin_y)),
    )


def _otsu(histogram: list[int]) -> int:
    """The brightness that best splits the pixels into two groups."""
    total = sum(histogram)
    total_sum = sum(value * count for value, count in enumerate(histogram))
    best, best_variance, seen, seen_sum = 127, 0.0, 0, 0
    for value, count in enumerate(histogram):
        seen += count
        seen_sum += value * count
        if not seen or seen == total:
            continue
        difference = seen_sum / seen - (total_sum - seen_sum) / (total - seen)
        variance = seen * (total - seen) * difference**2
        if variance > best_variance:
            best, best_variance = value, variance
    return best


def _largest_area(mask: Image.Image) -> tuple[int, tuple[int, int, int, int]] | None:
    """Pixel count and box of the largest connected white region."""
    width, height = mask.size
    pixels = bytearray(mask.tobytes())
    best: tuple[int, tuple[int, int, int, int]] | None = None
    for start, value in enumerate(pixels):
        if not value:
            continue
        pixels[start] = 0
        queue, count = deque([start]), 0
        left, top, right, bottom = width, height, 0, 0
        while queue:
            index = queue.popleft()
            y, x = divmod(index, width)
            count += 1
            left, right = min(left, x), max(right, x)
            top, bottom = min(top, y), max(bottom, y)
            for near, inside in (
                (index - 1, x > 0),
                (index + 1, x < width - 1),
                (index - width, y > 0),
                (index + width, y < height - 1),
            ):
                if inside and pixels[near]:
                    pixels[near] = 0
                    queue.append(near)
        if best is None or count > best[0]:
            best = count, (left, top, right, bottom)
    return best


def _even_light(gray: Image.Image) -> Image.Image:
    """Divide by the paper brightness around each point: shadows disappear, ink stays dark."""
    reduced = gray.reduce(8)
    background = reduced.filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.GaussianBlur(6))
    background = background.resize(gray.size, Image.Resampling.BILINEAR)
    flat = ImageMath.lambda_eval(
        lambda args: args["convert"](args["min"](args["g"] * 255 / (args["b"] + 1), 255), "L"),
        g=gray,
        b=background,
    )
    return ImageOps.autocontrast(flat, cutoff=1)

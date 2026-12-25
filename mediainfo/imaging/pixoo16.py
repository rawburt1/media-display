"""Local 16x16 artwork profiles, shared by the dashboard and Wi-Fi output."""

from __future__ import annotations

import hashlib
import logging
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageChops, ImageEnhance, ImageFilter, ImageOps, ImageStat

from mediainfo.cache import ImageCache, flatten_transparency
from mediainfo.imaging.led_image import (
    _ENHANCEMENT_FACTORS,
    _crop_square,
    _maybe_boost_dark_image,
    prepare_led_image,
)

logger = logging.getLogger(__name__)

PROFILES = (
    "classic_pixel",
    "retro_arcade",
    "posterize",
    "silhouette",
    "pop_art",
    "minimalist",
    "neon",
    "game_boy",
    "icon",
)
# Few enough colours to read as an icon rather than a shrunken photo.
_ICON_COLORS = 8
MODES = ("legacy", "auto", *PROFILES)


def pin_path(cache_dir: Path, ip: str, data: bytes) -> Path:
    # Match the cache's JPEG conversion when the user uploads the original PNG.
    normalized = data if data.startswith(b"\xff\xd8") else ImageCache._as_jpeg(data)
    digest = hashlib.sha256(normalized or data).hexdigest()
    key = hashlib.sha256(f"{ip}:{digest}".encode()).hexdigest()
    return cache_dir / "pixoo16-pins" / f"{key}.png"


def load_pin(cache_dir: Path, ip: str, data: bytes) -> Image.Image | None:
    """The frame saved for exactly this picture on this device, if any."""
    if not (cache_dir / "pixoo16-pins").is_dir():
        return None
    try:
        with Image.open(pin_path(cache_dir, ip, data)) as pin:
            if pin.size == (16, 16):
                return pin.convert("RGB")
    except FileNotFoundError:
        pass
    except OSError:
        logger.warning("Unreadable Pixoo 16 pin, rendering normally", exc_info=True)
    return None


def subject_crop(image: Image.Image) -> Image.Image:
    """Find a compact subject via local contrast and distance from the border colour."""
    w, h = image.size
    probe = image.copy()
    probe.thumbnail((96, 96))
    x, y = probe.size
    if min(x, y) < 4:
        return _crop_square(image, "automatic")
    border = Image.new("L", probe.size, 255)
    border.paste(0, (1, 1, x - 1, y - 1))
    background = Image.new("RGB", probe.size, tuple(ImageStat.Stat(probe, border).median))
    diff = ImageChops.difference(probe, background)
    edges = ImageChops.difference(probe, probe.filter(ImageFilter.GaussianBlur(2)))
    weights = ImageChops.add(diff, ImageEnhance.Brightness(edges).enhance(3)).convert("L")
    bounds = weights.point(lambda v: 255 if v > 35 else 0).getbbox()
    if not bounds:
        return _crop_square(image, "automatic")
    # Keep a margin around compact subjects, and never zoom more than 2x.
    x0, y0, x1, y1 = bounds
    side = min(w, h, max(min(w, h) // 2, round(1.25 * max((x1 - x0) * w / x, (y1 - y0) * h / y))))

    # For busy panoramas find the strongest contiguous window along each axis.
    def origin(axis, length, n):
        span = max(1, round(side * n / length))
        sums = [0] * n
        for j in range(y):
            for i in range(x):
                sums[(i, j)[axis]] += weights.getpixel((i, j))
        best = max(
            range(n - span + 1), key=lambda k: (sum(sums[k : k + span]), -abs(2 * k + span - n))
        )
        return min(length - side, round(best * length / n))

    left, top = origin(0, w, x), origin(1, h, y)
    return image.crop((left, top, left + side, top + side))


def _styles(base: Image.Image, limit: int) -> dict[str, Image.Image]:
    gray = ImageOps.autocontrast(base.convert("L"))
    edge = ImageChops.difference(gray, gray.filter(ImageFilter.GaussianBlur(1)))

    def reduce_colors(img, n):
        return img.quantize(colors=min(n, limit), dither=Image.Dither.NONE).convert("RGB")

    arcade = ImageEnhance.Color(base).enhance(1.65)
    arcade.paste("black", (0, 0, 16, 16), edge.point(lambda v: 255 if v > 48 else 0))
    pop = ImageOps.colorize(gray, "#2c075c", "#ffed38", "#f42362")
    neon = ImageOps.colorize(
        edge.point(lambda v: max(0, (v - 6) * 6)), "black", "#edffff", "#00eaca"
    )
    game = ImageOps.colorize(gray.point(lambda v: (v // 64) * 85), "#0f380f", "#9bbc0f")
    return {
        "classic_pixel": base,
        "retro_arcade": reduce_colors(arcade, 12),
        "posterize": reduce_colors(ImageOps.posterize(base, 3), 8),
        "silhouette": gray.point(lambda v: 255 if v >= 128 else 0).convert("RGB"),
        "pop_art": reduce_colors(pop, 6),
        "minimalist": reduce_colors(base.filter(ImageFilter.MedianFilter(3)), 4),
        "neon": reduce_colors(neon, 8),
        "game_boy": reduce_colors(game, 4),
    }


def _stretch_contrast(image: Image.Image) -> Image.Image:
    """Spread the tones towards full black and white, ignoring 2% outliers.
    One curve for all channels, so hues stay put."""
    histogram = image.convert("L").histogram()
    cutoff = sum(histogram) * 0.02

    def edge(levels: range) -> int:
        seen = 0
        for level in levels:
            seen += histogram[level]
            if seen > cutoff:
                return level
        return levels[-1]

    # Limited, so a flat or deliberately dark image isn't blown up into noise.
    low, high = min(60, edge(range(256))), max(160, edge(range(255, -1, -1)))
    curve = [max(0, min(255, round((v - low) * 255 / (high - low)))) for v in range(256)]
    return image.point(curve * 3)


def _remove_specks(image: Image.Image) -> Image.Image:
    """Blend in lone pixels whose colour no neighbour shares. Strongly
    contrasting ones stay: at this size a single pixel can be an eye."""

    def color(x: int, y: int) -> tuple[int, int, int]:
        r, g, b = image.getpixel((x, y))  # type: ignore[misc]
        return int(r), int(g), int(b)

    w, h = image.size
    result = image.copy()
    for y in range(h):
        for x in range(w):
            own = color(x, y)
            neighbours = [
                color(i, j)
                for j in range(max(0, y - 1), min(h, y + 2))
                for i in range(max(0, x - 1), min(w, x + 2))
                if (i, j) != (x, y)
            ]
            if own in neighbours:
                continue
            common = Counter(neighbours).most_common(1)[0][0]
            if max(abs(a - b) for a, b in zip(own, common)) < 90:
                result.putpixel((x, y), common)
    return result


def _icon(crop: Image.Image, limit: int, settings: dict) -> Image.Image:
    """Drawn like a 16x16 icon: strong light/dark contrast, at most eight
    colours, and each pixel the most common colour of its area - averaging
    gives muddy in-between colours, picking a single source pixel gives noise."""
    image = crop.resize((128, 128), Image.Resampling.BOX)
    if settings.get("dark_image_boost", True):
        image = _maybe_boost_dark_image(image)
    if settings.get("contrast_boost", "medium") != "off":
        image = _stretch_contrast(image)
    saturation = _ENHANCEMENT_FACTORS.get(settings.get("saturation_boost", "medium"), 1.3)
    image = ImageEnhance.Color(image).enhance(saturation)
    cell = 4
    detailed = (
        image.resize((16 * cell, 16 * cell), Image.Resampling.BOX)
        .quantize(colors=min(limit, _ICON_COLORS), kmeans=4, dither=Image.Dither.NONE)
        .convert("RGB")
    )
    icon = Image.new("RGB", (16, 16))
    for y in range(16):
        for x in range(16):
            box = (x * cell, y * cell, (x + 1) * cell, (y + 1) * cell)
            colors: list = detailed.crop(box).getcolors() or []
            icon.putpixel((x, y), max(colors)[1])
    return _remove_specks(icon)


def _score(frame: Image.Image, reference: Image.Image) -> float:
    """Balance contrast and legibility against lost colour, structure and speckle."""
    gray = frame.convert("L")
    contrast = min(1, ImageStat.Stat(gray).stddev[0] / 75)
    fidelity = 1 - sum(ImageStat.Stat(ImageChops.difference(frame, reference)).mean) / 765

    def detail(img):
        lum = img.convert("L")
        return ImageChops.difference(lum, lum.filter(ImageFilter.GaussianBlur(1)))

    error = ImageChops.difference(detail(frame), detail(reference))
    structure = 1 - min(1, ImageStat.Stat(error).mean[0] / 45)
    isolated = 0
    separation = 0.0
    rgb = frame.tobytes()

    def pixel(x: int, y: int) -> bytes:
        start = 3 * (16 * y + x)
        return rgb[start : start + 3]

    for x in range(16):
        for y in range(16):
            p = pixel(x, y)
            distances = [
                max(abs(a - b) for a, b in zip(p, pixel(i, j)))
                for i, j in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1))
                if 0 <= i < 16 and 0 <= j < 16
            ]
            isolated += min(distances) > 50
            separation += min(1, max(distances) / 110)
    return round(
        28 * contrast
        + 28 * fidelity
        + 24 * structure
        + 10 * separation / 256
        + 10 * (1 - isolated / 256),
        2,
    )


@dataclass
class Comparison:
    crop: Image.Image
    frames: dict[str, Image.Image]
    scores: dict[str, float]
    best: str


def compare(image: Image.Image, **settings) -> Comparison:
    image = flatten_transparency(image)
    strategy = settings.get("crop_strategy", "automatic")
    native = image.size == (16, 16)
    crop = (
        image
        if native
        else (subject_crop(image) if strategy == "automatic" else _crop_square(image, strategy))
    )
    # Bound work before sharpening even for very large posters.
    work = crop.copy()
    work.thumbnail((256, 256))
    limit = settings["palette_size"] = max(2, min(256, int(settings.get("palette_size", 24))))
    base = image if native else prepare_led_image(work, size=16, **settings)
    frames = {**_styles(base, limit), "icon": _icon(work, limit, settings)}
    reference = work.resize((16, 16), Image.Resampling.LANCZOS)
    scores = {name: _score(frame, reference) for name, frame in frames.items()}
    best = "classic_pixel" if native else max(scores, key=lambda k: scores[k])
    return Comparison(crop, frames, scores, best)

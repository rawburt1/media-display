"""Now-playing text drawn as a picture, for a small panel in a display mode
(mediainfo/display_modes.py)."""

from __future__ import annotations

import functools
import importlib.util
import math
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

from PIL import Image, ImageDraw, ImageFont

from mediainfo.models import NowPlaying

# (text, relative size, colour), top to bottom.
Line = Tuple[str, float, Tuple[int, int, int]]

_WHITE = (255, 255, 255)
_LIGHT = (190, 215, 255)
_GREY = (150, 150, 150)
_MIN_SIZE = 8


def minutes_left(item: NowPlaying) -> Optional[int]:
    """Whole minutes, rounded up; None if unknown."""
    position, duration = item.position_seconds, item.duration_seconds
    if position is None or duration is None:
        return None
    if not math.isfinite(position) or not math.isfinite(duration) or duration <= 0:
        return None
    return max(math.ceil((duration - position) / 60), 0)


def lines_for(item: NowPlaying) -> Tuple[Line, ...]:
    """What the picture depends on: render(size, lines_for(item)) draws it."""
    if item.media_type == "music":
        lines = [
            (item.subtitle, 0.7, _LIGHT),
            (item.title, 1.0, _WHITE),
            (item.album, 0.6, _GREY),
        ]
    else:
        left = minutes_left(item)
        time_left = "" if left is None else f"{left} min left"
        lines = [(item.title, 1.0, _WHITE), (time_left, 0.7, _LIGHT)]
    cleaned = ((" ".join(text.split()), size, color) for text, size, color in lines)
    return tuple(line for line in cleaned if line[0])


@functools.lru_cache(maxsize=1)
def _font_path() -> Optional[str]:
    """DejaVu, which covers most alphabets, if it is installed: matplotlib
    (which wordcloud needs) brings it along. None: Pillow's own font, which
    covers western European languages."""
    spec = importlib.util.find_spec("matplotlib")
    if spec is not None and spec.origin:
        path = Path(spec.origin).parent / "mpl-data/fonts/ttf/DejaVuSans.ttf"
        if path.is_file():
            return str(path)
    return None


@functools.lru_cache(maxsize=64)
def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    path = _font_path()
    if path is not None:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            pass
    return ImageFont.load_default(size)


def _wrap(text: str, font, width: int) -> List[str]:
    """Break between words, and inside one only if it is wider than a row."""
    rows = [""]
    for word in text.split():
        candidate = f"{rows[-1]} {word}".strip()
        if font.getlength(candidate) <= width:
            rows[-1] = candidate
            continue
        if rows[-1]:
            rows.append("")
        for char in word:
            if rows[-1] and font.getlength(rows[-1] + char) > width:
                rows.append("")
            rows[-1] += char
    return rows


def _shorten(row: str, font, width: int) -> str:
    while row and font.getlength(row + "…") > width:
        row = row[:-1]
    return row.rstrip() + "…"


def render(size: Tuple[int, int], lines: Sequence[Line]) -> Image.Image:
    """`lines` centred on black: as large as fits, at most three rows each."""
    width, height = size
    image = Image.new("RGB", size)
    margin = max(width // 16, 1)
    room = width - 2 * margin
    largest = max(min(width, height) // 7, _MIN_SIZE)
    base = largest
    while True:
        blocks = []
        for text, scale, color in lines:
            font = _font(max(round(base * scale), _MIN_SIZE))
            rows = _wrap(text, font, room)
            fits = len(rows) <= 3
            if not fits:
                rows = [*rows[:2], _shorten(rows[2], font, room)]
            ascent, descent = font.getmetrics() if hasattr(font, "getmetrics") else (base, 0)
            blocks.append((rows, font, ascent + descent, color, fits))
        gap = max(base // 3, 1)
        total = sum(len(b[0]) * b[2] for b in blocks) + gap * max(len(blocks) - 1, 0)
        if (total <= height - 2 * margin and all(b[4] for b in blocks)) or base <= largest // 2:
            break
        base = max(int(base * 0.9), largest // 2)
    draw = ImageDraw.Draw(image)
    y = max((height - total) / 2, 0)
    for rows, font, row_height, color, _ in blocks:
        for row in rows:
            draw.text(((width - font.getlength(row)) / 2, y), row, font=font, fill=color)
            y += row_height
        y += gap
    return image

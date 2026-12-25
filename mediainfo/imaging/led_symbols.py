"""16x16 symbols with a progress bar, for the Pixoo 16 in a display mode
(mediainfo/display_modes.py)."""

from __future__ import annotations

import math
from typing import Optional, Tuple

from PIL import Image

from mediainfo.models import NowPlaying

SIZE = 16

_NOTE = """
................
.....#########..
.....#########..
.....#########..
.....##.....##..
.....##.....##..
.....##.....##..
.....##.....##..
.....##.....##..
..#####..#####..
.######.######..
.######.######..
..####...####...
"""
_FILM = """
................
.##############.
.#..#..##..#..#.
.##############.
.#............#.
.#....##......#.
.#....####....#.
.#....#####...#.
.#....####....#.
.#....##......#.
.##############.
.#..#..##..#..#.
.##############.
"""
_STAR = """
................
.......##.......
.......##.......
......####......
......####......
.##############.
..############..
...##########...
....########....
....########....
...####..####...
...###....###...
..##........##..
"""
_HEART = """
................
..###......###..
.#####....#####.
.######..######.
.##############.
.##############.
.##############.
..############..
...##########...
....########....
.....######.....
......####......
.......##.......
"""
_GHOST = """
................
.....######.....
...##########...
..############..
..###..##..###..
..###..##..###..
..############..
..############..
..############..
..############..
..############..
..###.####.###..
...#...##...#...
"""
_SYMBOLS = {
    "note": (_NOTE, (0, 210, 255)),
    "film": (_FILM, (255, 255, 255)),
    "star": (_STAR, (255, 200, 0)),
    "heart": (_HEART, (255, 40, 70)),
    "ghost": (_GHOST, (190, 230, 255)),
}
# First match wins, whatever order the item's genres come in.
_GENRES = (
    ("star", ("science fiction", "science-fiction", "sci-fi", "scifi")),
    ("heart", ("romance", "romantic", "romantik")),
    ("ghost", ("horror", "skräck")),
)
_BAR_DONE = (0, 255, 90)
_BAR_LEFT = (28, 28, 28)


def symbol_for(item: NowPlaying) -> str:
    if item.media_type == "music":
        return "note"
    genres = " / ".join(item.genres).casefold()
    return next((name for name, words in _GENRES if any(w in genres for w in words)), "film")


def progress_columns(item: NowPlaying) -> Optional[int]:
    """How many of the 16 columns have been played; None if unknown."""
    position, duration = item.position_seconds, item.duration_seconds
    if position is None or duration is None:
        return None
    if not math.isfinite(position) or not math.isfinite(duration) or duration <= 0:
        return None
    return min(max(math.floor(SIZE * position / duration), 0), SIZE)


def frame_key(item: NowPlaying) -> Tuple[str, Optional[int]]:
    """What the picture depends on: render(*frame_key(item)) draws it."""
    return symbol_for(item), progress_columns(item)


def render(symbol: str, columns: Optional[int]) -> Image.Image:
    rows, color = _SYMBOLS[symbol]
    image = Image.new("RGB", (SIZE, SIZE))
    for y, row in enumerate(rows.split()):
        for x, cell in enumerate(row):
            if cell == "#":
                image.putpixel((x, y), color)
    if columns is not None:
        for x in range(SIZE):
            for y in (SIZE - 2, SIZE - 1):
                image.putpixel((x, y), _BAR_DONE if x < columns else _BAR_LEFT)
    return image

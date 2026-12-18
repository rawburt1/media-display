"""A 5-pixel-high capital-letter font for small LED screens (the Pixoo64).

Glyphs are 5 rows tall and 1-5 pixels wide (most 3), one pixel apart. Å, Ä
and Ö keep the letter itself 5 rows tall and put their dots or ring on the
row just above it, so a line of text still takes 5 rows plus one row of
headroom above.
"""

from __future__ import annotations

import unicodedata
from functools import lru_cache
from typing import Dict, List, Tuple

from PIL import Image

HEIGHT = 5
_SPACING = 1

_BASE: Dict[str, str] = {
    "A": ".#.|#.#|###|#.#|#.#",
    "B": "##.|#.#|##.|#.#|##.",
    "C": ".##|#..|#..|#..|.##",
    "D": "##.|#.#|#.#|#.#|##.",
    "E": "###|#..|##.|#..|###",
    "F": "###|#..|##.|#..|#..",
    "G": ".##|#..|#.#|#.#|.##",
    "H": "#.#|#.#|###|#.#|#.#",
    "I": "###|.#.|.#.|.#.|###",
    "J": "..#|..#|..#|#.#|.#.",
    "K": "#.#|#.#|##.|#.#|#.#",
    "L": "#..|#..|#..|#..|###",
    "M": "#...#|##.##|#.#.#|#...#|#...#",
    "N": "#..#|##.#|#.##|#..#|#..#",
    "O": ".#.|#.#|#.#|#.#|.#.",
    "P": "##.|#.#|##.|#..|#..",
    "Q": ".#.|#.#|#.#|##.|.##",
    "R": "##.|#.#|##.|#.#|#.#",
    "S": ".##|#..|.#.|..#|##.",
    "T": "###|.#.|.#.|.#.|.#.",
    "U": "#.#|#.#|#.#|#.#|###",
    "V": "#.#|#.#|#.#|#.#|.#.",
    "W": "#...#|#...#|#.#.#|##.##|#...#",
    "X": "#.#|#.#|.#.|#.#|#.#",
    "Y": "#.#|#.#|.#.|.#.|.#.",
    "Z": "###|..#|.#.|#..|###",
    "0": "###|#.#|#.#|#.#|###",
    "1": ".#.|##.|.#.|.#.|###",
    "2": "##.|..#|.#.|#..|###",
    "3": "##.|..#|.#.|..#|##.",
    "4": "#.#|#.#|###|..#|..#",
    "5": "###|#..|##.|..#|##.",
    "6": ".##|#..|###|#.#|###",
    "7": "###|..#|.#.|.#.|.#.",
    "8": "###|#.#|###|#.#|###",
    "9": "###|#.#|###|..#|##.",
    " ": "..|..|..|..|..",
    ".": ".|.|.|.|#",
    ",": ".|.|.|#|#",
    "'": "#|#|.|.|.",
    "!": "#|#|#|.|#",
    "?": "##.|..#|.#.|...|.#.",
    "-": "...|...|###|...|...",
    ":": ".|#|.|#|.",
    "&": ".#.|#.#|.#.|#.#|.##",
    "/": "..#|..#|.#.|#..|#..",
    "(": ".#|#.|#.|#.|.#",
    ")": "#.|.#|.#|.#|#.",
    "+": "...|.#.|###|.#.|...",
}

# Marks drawn on the row above the letter.
_MARKED = {"Å": ("A", ".#."), "Ä": ("A", "#.#"), "Ö": ("O", "#.#")}

# Glyph: (mark row or "", the 5 letter rows).
Glyph = Tuple[str, List[str]]


@lru_cache(maxsize=1)
def _glyphs() -> Dict[str, Glyph]:
    glyphs: Dict[str, Glyph] = {ch: ("", rows.split("|")) for ch, rows in _BASE.items()}
    for ch, (base, mark) in _MARKED.items():
        glyphs[ch] = (mark, glyphs[base][1])
    return glyphs


def normalize(text: str) -> str:
    """Text reduced to what the font can draw: capitals, accents dropped
    (except Å/Ä/Ö), anything else removed, runs of spaces collapsed."""
    glyphs = _glyphs()
    out = []
    for ch in text.upper():
        if ch.isspace():
            out.append(" ")
        elif ch in glyphs:
            out.append(ch)
        else:
            out.append("".join(c for c in unicodedata.normalize("NFKD", ch) if c in glyphs))
    return " ".join("".join(out).split())


def text_width(text: str) -> int:
    """Width in pixels of already normalized text."""
    glyphs = _glyphs()
    widths = [len(glyphs[ch][1][0]) for ch in text if ch in glyphs]
    return sum(widths) + _SPACING * (len(widths) - 1) if widths else 0


def draw_text(img: Image.Image, text: str, x: int, y: int, color: Tuple[int, int, int]) -> None:
    """Draw already normalized text with the letters' top row at y (marks
    for Å/Ä/Ö go on row y - 1). Pixels outside the image are skipped."""
    glyphs = _glyphs()
    pixels = img.load()
    assert pixels is not None
    for ch in text:
        if ch not in glyphs:
            continue
        mark, rows = glyphs[ch]
        for dy, row in enumerate(([mark] if mark else []) + rows):
            py = y + dy - (1 if mark else 0)
            for dx, bit in enumerate(row):
                px = x + dx
                if bit == "#" and 0 <= px < img.width and 0 <= py < img.height:
                    pixels[px, py] = color
        x += len(rows[0]) + _SPACING

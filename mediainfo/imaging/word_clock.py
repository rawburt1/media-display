"""The Swedish word clock drawn as a small LED image (the Pixoo64's idle clock).

Reads the time exactly like the web word clocks (mediainfo/outputs/static/
ordklocka/tid.js): 00:00-12:59 the classic way ("fem i halv ett") with
12-hour names, from 13:00 digitally ("arton tjugofem") unless twelve_hour
is set (then always the classic way), in 5-minute steps
with the minutes beyond shown as up to four dots. The letters use the same
5x7 dot font as the bus sign and domino clocks, parsed from pixelfont.js so
there is only one copy of it.
"""

from __future__ import annotations

import datetime
import math
import re
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Callable, Dict, List, NamedTuple, Optional, Sequence, Tuple

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter

_FONT_JS = (
    Path(__file__).resolve().parent.parent / "outputs" / "static" / "ordklocka" / "pixelfont.js"
)

# Hour words 0-23. Hour 0 reads "tolv" (kvart över tolv).
_HOUR_WORDS: List[List[str]] = [
    ["TOLV"], ["ETT"], ["TVÅ"], ["TRE"], ["FYRA"], ["FEM"], ["SEX"], ["SJU"],
    ["ÅTTA"], ["NIO"], ["TIO"], ["ELVA"], ["TOLV"], ["TRETTON"], ["FJORTON"],
    ["FEMTON"], ["SEXTON"], ["SJUTTON"], ["ARTON"], ["NITTON"], ["TJUGO"],
    ["TJUGO", "ETT"], ["TJUGO", "TVÅ"], ["TJUGO", "TRE"],
]  # fmt: skip

# Digital reading, one inner list per spoken word.
_DIGITAL_MINUTES: Dict[int, List[List[str]]] = {
    0: [], 5: [["NOLL"], ["FEM"]], 10: [["TIO"]], 15: [["FEMTON"]],
    20: [["TJUGO"]], 25: [["TJUGO", "FEM"]], 30: [["TRETTIO"]],
    35: [["TRETTIO", "FEM"]], 40: [["FYRTIO"]], 45: [["FYRTIO", "FEM"]],
    50: [["FEMTIO"]], 55: [["FEMTIO", "FEM"]],
}  # fmt: skip

# Accepted phrasings: "tjugo" says "tjugo över"/"tjugo i" at :20/:40,
# "halv" says "tio i halv"/"tio över halv" (the web clocks' 20/40 toggle).
PHRASES = ("tjugo", "halv")


def _classic_phrase(m5: int, phrase: str) -> Tuple[List[str], int]:
    """Minute words for the classic reading and whether they refer to the next hour."""
    if m5 == 20 and phrase == "halv":
        return ["TIO", "I", "HALV"], 1
    if m5 == 40 and phrase == "halv":
        return ["TIO", "ÖVER", "HALV"], 1
    return {
        0: ([], 0),
        5: (["FEM", "ÖVER"], 0),
        10: (["TIO", "ÖVER"], 0),
        15: (["KVART", "ÖVER"], 0),
        20: (["TJUGO", "ÖVER"], 0),
        25: (["FEM", "I", "HALV"], 1),
        30: (["HALV"], 1),
        35: (["FEM", "ÖVER", "HALV"], 1),
        40: (["TJUGO", "I"], 1),
        45: (["KVART", "I"], 1),
        50: (["TIO", "I"], 1),
        55: (["FEM", "I"], 1),
    }[m5]


class Reading(NamedTuple):
    """What the clock says: the lines after "KLOCKAN ÄR", plus 0-4 extra minutes."""

    lines: Tuple[str, ...]
    extra: int
    digital: bool = False


def spoken_lines(
    hour: int, minute: int, phrase: str = "tjugo", twelve_hour: bool = False
) -> Reading:
    """The lines shown after "KLOCKAN ÄR", like sida.js's lines():
    classic ("FEM I HALV", "TRE"), digital ("FJORTON", "TJUGOFEM").
    With twelve_hour the afternoon reads classic too (14:25 "FEM I HALV TRE")."""
    m5 = minute - minute % 5
    extra = minute % 5
    if hour >= 13 and not twelve_hour:
        hour_word = "".join(_HOUR_WORDS[hour])
        minutes = " ".join("".join(parts) for parts in _DIGITAL_MINUTES[m5])
        return Reading((hour_word, minutes) if minutes else (hour_word,), extra, True)
    minute_words, bump = _classic_phrase(m5, phrase)
    hour_word = "".join(_HOUR_WORDS[(hour + bump) % 12])
    if minute_words:
        return Reading((" ".join(minute_words), hour_word), extra)
    return Reading((hour_word,), extra)


@lru_cache(maxsize=1)
def _glyphs() -> Dict[str, List[str]]:
    """pixelfont.js's glyphs, 9 rows each: two rows for dots/ring, then 7 rows of letter."""
    source = _FONT_JS.read_text(encoding="utf-8")
    base = {ch: s.split("|") for ch, s in re.findall(r'"?([A-Z0-9:+.\- ])"?: "([.#|]+)"', source)}
    blank = ["....."] * 2
    glyphs = {ch: blank + rows for ch, rows in base.items()}
    glyphs["Ä"] = [".#.#.", "....."] + base["A"]
    glyphs["Ö"] = [".#.#.", "....."] + base["O"]
    glyphs["Å"] = ["..#..", ".#.#.", "..#..", ".###.", "#...#", "#...#", "#####", "#...#", "#...#"]
    glyphs.update(_LOWERCASE)
    return glyphs


# Lower-case letters in the same 5x7 style (pixelfont.js has only capitals):
# 2 rows for dots/ring, 7 rows with a 5-row x-height, and 2 more rows for
# the descenders of g, j, p, q and y, which hang into the gap below.
def _lower(body: str, top: str = ".....|.....") -> List[str]:
    return top.split("|") + body.split("|")


_X = ".....|....."  # no ascender: the x-height starts on the third body row
_LOWERCASE: Dict[str, List[str]] = {
    "a": _lower(f"{_X}|.###.|....#|.####|#...#|.####"),
    "b": _lower("#....|#....|#.##.|##..#|#...#|#...#|####."),
    "c": _lower(f"{_X}|.###.|#....|#....|#...#|.###."),
    "d": _lower("....#|....#|.##.#|#..##|#...#|#...#|.####"),
    "e": _lower(f"{_X}|.###.|#...#|#####|#....|.###."),
    "f": _lower("..##.|.#..#|.#...|###..|.#...|.#...|.#..."),
    "g": _lower(f"{_X}|.####|#...#|#...#|#...#|.####|....#|.###."),
    "h": _lower("#....|#....|#.##.|##..#|#...#|#...#|#...#"),
    "i": _lower("..#..|.....|.##..|..#..|..#..|..#..|.###."),
    "j": _lower("...#.|.....|..##.|...#.|...#.|...#.|...#.|#..#.|.##.."),
    "k": _lower("#....|#....|#..#.|#.#..|##...|#.#..|#..#."),
    "l": _lower(".##..|..#..|..#..|..#..|..#..|..#..|.###."),
    "m": _lower(f"{_X}|##.#.|#.#.#|#.#.#|#...#|#...#"),
    "n": _lower(f"{_X}|#.##.|##..#|#...#|#...#|#...#"),
    "o": _lower(f"{_X}|.###.|#...#|#...#|#...#|.###."),
    "p": _lower(f"{_X}|####.|#...#|#...#|#...#|####.|#....|#...."),
    "q": _lower(f"{_X}|.####|#...#|#...#|#...#|.####|....#|....#"),
    "r": _lower(f"{_X}|#.##.|##..#|#....|#....|#...."),
    "s": _lower(f"{_X}|.###.|#....|.###.|....#|####."),
    "t": _lower(".#...|.#...|###..|.#...|.#...|.#..#|..##."),
    "u": _lower(f"{_X}|#...#|#...#|#...#|#..##|.##.#"),
    "v": _lower(f"{_X}|#...#|#...#|#...#|.#.#.|..#.."),
    "w": _lower(f"{_X}|#...#|#...#|#.#.#|#.#.#|.#.#."),
    "x": _lower(f"{_X}|#...#|.#.#.|..#..|.#.#.|#...#"),
    "y": _lower(f"{_X}|#...#|#...#|#...#|#...#|.####|....#|.###."),
    "z": _lower(f"{_X}|#####|...#.|..#..|.#...|#####"),
    "ä": _lower(".#.#.|.....|.###.|....#|.####|#...#|.####"),
    "ö": _lower(".#.#.|.....|.###.|#...#|#...#|#...#|.###."),
    "å": _lower(".#.#.|..#..|.###.|....#|.####|#...#|.####", top=".....|..#.."),
}


_GLYPH_W, _GLYPH_H, _ADVANCE = 5, 9, 6
_HEADER = "KLOCKAN ÄR"
# Warm white on black; the header is dimmer so the time stands out.
_HEADER_COLOR = (150, 110, 60)
_TIME_COLOR = (255, 196, 110)


def _draw_text(img: Image.Image, text: str, x: int, y: int, color: Tuple[int, int, int]) -> None:
    glyphs = _glyphs()
    pixels = img.load()
    assert pixels is not None
    for i, ch in enumerate(text):
        rows = glyphs.get(ch, glyphs[" "])
        for dy, row in enumerate(rows):
            for dx, bit in enumerate(row):
                px, py = x + i * _ADVANCE + dx, y + dy
                if bit == "#" and 0 <= px < img.width and 0 <= py < img.height:
                    pixels[px, py] = color


def draw_text(img: Image.Image, text: str, x: int, y: int, color: Tuple[int, int, int]) -> None:
    """Draw text in the 5x7 font. Each glyph is 9 rows: two for dots and
    rings above the letter, so the letter itself starts at y + 2."""
    _draw_text(img, text, x, y, color)


def text_width(text: str) -> int:
    return len(text) * _ADVANCE - 1


def display_lines(reading: Reading, size: int = 64) -> List[str]:
    """The time's lines as they fit across the display. Digital readings keep
    the hour on its own line ("TJUGOTRE" / "FYRTIOFEM"); classic ones are
    wrapped word by word, so "FEM ÖVER HALV TOLV" becomes "FEM ÖVER" / "HALV TOLV"."""
    if reading.digital:
        return list(reading.lines)
    lines: List[str] = []
    for word in " ".join(reading.lines).split():
        if lines and text_width(f"{lines[-1]} {word}") <= size:
            lines[-1] += f" {word}"
        else:
            lines.append(word)
    return lines


Color = Tuple[int, int, int]

# Looks for the clock: "plain" (warm white on black) and "neon" (glowing
# tubes on a dark brick wall, like /ordklocka/neon).
THEMES = ("plain", "neon")

# Neon tube colors, same as neon.html's default theme.
_NEON_HEADER = (63, 240, 255)
_NEON_TIME = (255, 79, 216)


# Letter case, chosen separately for the "KLOCKAN ÄR" header and the time:
# "upper" (all capitals, "FEM I HALV TRE") or "sentence" (only the first
# letter capital, "Fem i halv tre").
CASES = ("upper", "sentence")


def _cased(lines: List[str], case: str) -> List[str]:
    """Lines of one phrase in the given letter case - with "sentence", only
    the very first letter stays a capital."""
    if case != "sentence":
        return lines
    lowered = [line.lower() for line in lines]
    if lowered and lowered[0]:
        lowered[0] = lowered[0][0].upper() + lowered[0][1:]
    return lowered


def _layout(
    reading: Reading, size: int, header_case: str = "upper", time_case: str = "upper"
) -> List[Tuple[str, int, int, bool]]:
    """(text, x, y, is_header) for "KLOCKAN ÄR" and the time's lines,
    centered and spread over the height but kept together as one text."""
    lines = _cased([_HEADER], header_case) + _cased(display_lines(reading, size), time_case)
    gap = min(9, (size - 12 - len(lines) * _GLYPH_H) // max(1, len(lines) - 1))
    block = len(lines) * _GLYPH_H + (len(lines) - 1) * gap
    y = (size - block) // 2
    placed = []
    for i, text in enumerate(lines):
        placed.append((text, (size - text_width(text)) // 2, y, i == 0))
        y += _GLYPH_H + gap
    return placed


def _corner_dots(img: Image.Image, extra: int, color: Color) -> None:
    """Minutes past the 5-minute step as 2x2 dots in the corners, clockwise
    from the top left, like a classic word clock."""
    size = img.width
    corners = [(1, 1), (size - 3, 1), (size - 3, size - 3), (1, size - 3)]
    for cx, cy in corners[:extra]:
        for dx in range(2):
            for dy in range(2):
                img.putpixel((cx + dx, cy + dy), color)


def _draw(
    reading: Reading,
    img: Image.Image,
    header: Color,
    time: Color,
    header_case: str = "upper",
    time_case: str = "upper",
) -> None:
    for text, x, y, is_header in _layout(reading, img.width, header_case, time_case):
        _draw_text(img, text, x, y, header if is_header else time)
    _corner_dots(img, reading.extra, time)


def _mix_white(color: Color, amount: float) -> Color:
    r, g, b = color
    return (
        round(r * amount + 255 * (1 - amount)),
        round(g * amount + 255 * (1 - amount)),
        round(b * amount + 255 * (1 - amount)),
    )


def _brick_wall(size: int) -> Image.Image:
    """A very dark brick wall: 4-pixel courses with offset joints."""
    img = Image.new("RGB", (size, size), (26, 12, 10))
    pixels = img.load()
    assert pixels is not None
    for y in range(size):
        course, row = divmod(y, 4)
        for x in range(size):
            joint = (x + (4 if course % 2 else 0)) % 8 == 0
            if row == 3 or joint:
                pixels[x, y] = (8, 4, 4)
            elif (x * 7 + course * 13) % 11 == 0:
                pixels[x, y] = (32, 15, 12)  # a little texture in the brick
    return img


# Draws onto an image in the given (header, main) colors.
_DrawFn = Callable[[Image.Image, Color, Color], None]


def _render_neon(draw: _DrawFn, size: int) -> Image.Image:
    # The glow: the tubes in full color, blurred and added onto the wall.
    tubes = Image.new("RGB", (size, size))
    draw(tubes, _NEON_HEADER, _NEON_TIME)
    glow = tubes.filter(ImageFilter.GaussianBlur(1.6))
    glow = ImageEnhance.Brightness(glow).enhance(1.8)
    img = ImageChops.add(_brick_wall(size), glow)
    # The tubes themselves: almost white-hot, tinted by their gas.
    core = Image.new("RGB", (size, size))
    draw(core, _mix_white(_NEON_HEADER, 0.45), _mix_white(_NEON_TIME, 0.45))
    img.paste(core, mask=core.convert("L").point(lambda v: 255 if v else 0))
    return img


def theme_colors(theme: str) -> Tuple[Color, Color]:
    """The (header, main) text colors of a theme - for text drawn by
    something else in the clock's colors (e.g. the Pixoo's own scrolling
    text)."""
    if theme == "neon":
        return _NEON_HEADER, _NEON_TIME
    return _HEADER_COLOR, _TIME_COLOR


def _render_themed(draw: _DrawFn, size: int, theme: str) -> Image.Image:
    if theme == "neon":
        return _render_neon(draw, size)
    img = Image.new("RGB", (size, size), (0, 0, 0))
    draw(img, _HEADER_COLOR, _TIME_COLOR)
    return img


def render(
    reading: Reading,
    size: int = 64,
    theme: str = "plain",
    header_case: str = "upper",
    time_case: str = "upper",
) -> Image.Image:
    """Draw "KLOCKAN ÄR" and the time's lines centered, with the minutes past
    the 5-minute step as 1-4 dots in the corners. header_case/time_case:
    see CASES."""
    return _render_themed(
        lambda img, header, time: _draw(reading, img, header, time, header_case, time_case),
        size,
        theme,
    )


def render_digits(
    at: datetime.time, theme: str = "plain", twelve_hour: bool = False
) -> Image.Image:
    """The time as digits for a 16x16 display, too small for words: hours
    above minutes, in the theme's two text colors on black (the neon glow and
    brick wall would drown digits this small)."""
    hour = (at.hour % 12 or 12) if twelve_hour else at.hour
    dim, main = theme_colors(theme)
    img = Image.new("RGB", (16, 16))
    x = (16 - text_width("00")) // 2
    # Digits start two rows into their glyphs, so these fill rows 0-6 and 9-15.
    _draw_text(img, f"{hour:02d}", x, -2, main)
    _draw_text(img, f"{at.minute:02d}", x, 7, dim)
    return img


# One block of text: its (text, dim) lines and the (x, y, width, height)
# box they are centered in.
TextBlock = Tuple[Sequence[Tuple[str, bool]], Tuple[int, int, int, int]]


# A round clock: the (x, y, width, height) box it fills, and the time it shows.
AnalogClock = Tuple[Tuple[int, int, int, int], datetime.time]


def _draw_analog(img: Image.Image, clock: AnalogClock, dial: Color, hands: Color) -> None:
    """A round clock face: a ring and hour dots in the dial color, hour and
    minute hands in the hands color."""
    (bx, by, bw, bh), at = clock
    r = (min(bw, bh) - 4) // 2
    cx, cy = bx + bw // 2, by + bh // 2
    draw = ImageDraw.Draw(img)
    draw.ellipse((cx - r, cy - r, cx + r, cy + r), outline=dial)
    for mark in range(12):
        a = math.radians(mark * 30)
        tick = 3 if mark % 3 == 0 else 1
        outer, inner = r - 2, r - 1 - tick
        draw.line(
            (
                cx + round(inner * math.sin(a)),
                cy - round(inner * math.cos(a)),
                cx + round(outer * math.sin(a)),
                cy - round(outer * math.cos(a)),
            ),
            fill=dial,
        )
    minute_angle = math.radians(at.minute * 6)
    hour_angle = math.radians((at.hour % 12) * 30 + at.minute * 0.5)
    for angle, length, width in ((hour_angle, r * 0.5, 2), (minute_angle, r * 0.8, 1)):
        end = (cx + round(length * math.sin(angle)), cy - round(length * math.cos(angle)))
        draw.line((cx, cy, *end), fill=hands, width=width)
    draw.point((cx, cy), fill=hands)


def render_blocks(
    blocks: Sequence[TextBlock],
    size: int = 64,
    theme: str = "plain",
    max_gap: int = 9,
    analog: Optional[AnalogClock] = None,
) -> Image.Image:
    """Draw blocks of (text, dim) lines in the clock's font and look, each
    centered in its box, lines spread at most max_gap apart. Dim lines get
    the "KLOCKAN ÄR" header color, the others the time color. Text should
    already fit its box - see fit_text(). With analog, a round clock is
    drawn in its box too, in the same colors."""

    def draw(img: Image.Image, header: Color, main: Color) -> None:
        if analog is not None:
            _draw_analog(img, analog, header, main)
        for lines, (bx, by, bw, bh) in blocks:
            gap = 0
            if len(lines) > 1:
                gap = max(0, min(max_gap, (bh - len(lines) * _GLYPH_H) // (len(lines) - 1)))
            block = len(lines) * _GLYPH_H + max(0, len(lines) - 1) * gap
            y = by + (bh - block) // 2
            for text, dim in lines:
                _draw_text(img, text, bx + (bw - text_width(text)) // 2, y, header if dim else main)
                y += _GLYPH_H + gap

    return _render_themed(draw, size, theme)


def render_lines(
    lines: Sequence[Tuple[str, bool]],
    size: int = 64,
    theme: str = "plain",
    area_height: Optional[int] = None,
    max_gap: int = 9,
) -> Image.Image:
    """render_blocks() with one block across the top area_height rows
    (default: the whole display)."""
    height = size if area_height is None else area_height
    return render_blocks([(lines, (0, 0, size, height))], size, theme, max_gap)


# Characters with a glyph besides A-Z/a-z/0-9, and stand-ins for common ones without.
_KEEP = set("ÅÄÖåäö :+.-")
_REPLACE = {"&": "+", "/": "-", "_": "-", "–": "-", "—": "-"}


def _drawable(ch: str) -> bool:
    return "A" <= ch <= "Z" or "a" <= ch <= "z" or "0" <= ch <= "9"


def font_text(text: str, upper: bool = True) -> str:
    """Text reduced to what the font can draw - upper-cased unless upper is
    False: accents dropped (except Å/Ä/Ö), a few stand-ins, anything else
    removed, and no punctuation left dangling at either end."""
    out = []
    for ch in text.upper() if upper else text:
        ch = _REPLACE.get(ch, ch)
        if ch not in _KEEP and not _drawable(ch):
            ch = "".join(c for c in unicodedata.normalize("NFKD", ch) if _drawable(c))
        elif ch.isspace():
            ch = " "
        out.append(ch)
    # Trailing "..." or a leading "-" would just waste a line on its own.
    return " ".join("".join(out).split()).strip(" .:-+")


def chars_per_line(size: int = 64) -> int:
    """How many letters fit across a display this many pixels wide."""
    return (size + 1) // _ADVANCE


def fit_text(text: str, max_lines: int, size: int = 64, upper: bool = True) -> List[str]:
    """Word-wrap font_text(text, upper) to lines that fit across the
    display, at most max_lines of them; a word too long for a line is
    broken, and text that doesn't fit ends in "."."""
    per_line = chars_per_line(size)
    words: List[str] = []
    for word in font_text(text, upper).split():
        words += [word[i : i + per_line] for i in range(0, len(word), per_line)]
    lines: List[str] = []
    for word in words:
        if lines and len(lines[-1]) + 1 + len(word) <= per_line:
            lines[-1] += f" {word}"
        else:
            lines.append(word)
    if max_lines <= 0:
        return []
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1][: per_line - 1].rstrip() + "."
    return lines


def render_now(
    phrase: str = "tjugo",
    size: int = 64,
    now: Optional[datetime.datetime] = None,
    theme: str = "plain",
    twelve_hour: bool = False,
    header_case: str = "upper",
    time_case: str = "upper",
) -> Tuple[Reading, Image.Image]:
    now = now or datetime.datetime.now()
    reading = spoken_lines(now.hour, now.minute, phrase, twelve_hour)
    return reading, render(reading, size, theme, header_case, time_case)

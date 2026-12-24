"""Tests for the Pixoo64 word clock image (mediainfo/imaging/word_clock.py)."""

from __future__ import annotations

import datetime

import pytest

from mediainfo.imaging import word_clock as w


@pytest.mark.parametrize(
    "hour, minute, phrase, lines, extra",
    [
        (9, 40, "tjugo", ("TJUGO I", "TIO"), 0),
        (9, 40, "halv", ("TIO ÖVER HALV", "TIO"), 0),
        (9, 22, "tjugo", ("TJUGO ÖVER", "NIO"), 2),
        (12, 25, "tjugo", ("FEM I HALV", "ETT"), 0),
        (0, 15, "tjugo", ("KVART ÖVER", "TOLV"), 0),
        (3, 0, "tjugo", ("TRE",), 0),
        (13, 0, "tjugo", ("TRETTON",), 0),
        (19, 5, "tjugo", ("NITTON", "NOLL FEM"), 0),
        (23, 47, "halv", ("TJUGOTRE", "FYRTIOFEM"), 2),
    ],
)
def test_reads_the_time_like_the_web_clocks(hour, minute, phrase, lines, extra):
    reading = w.spoken_lines(hour, minute, phrase)
    assert reading.lines == lines
    assert reading.extra == extra
    assert reading.digital == (hour >= 13)


def test_classic_lines_wrap_to_fit_while_digital_keeps_the_hour_apart():
    assert w.display_lines(w.spoken_lines(9, 35)) == ["FEM ÖVER", "HALV TIO"]
    assert w.display_lines(w.spoken_lines(18, 35)) == ["ARTON", "TRETTIOFEM"]


@pytest.mark.parametrize(
    ("hour", "minute", "lines"),
    [
        (14, 25, ("FEM I HALV", "TRE")),
        (13, 0, ("ETT",)),
        (23, 45, ("KVART I", "TOLV")),
        (12, 40, ("TJUGO I", "ETT")),
        (9, 10, ("TIO ÖVER", "NIO")),
    ],
)
def test_twelve_hour_reads_the_afternoon_the_classic_way(hour, minute, lines):
    reading = w.spoken_lines(hour, minute, twelve_hour=True)
    assert reading.lines == lines
    assert not reading.digital


@pytest.mark.parametrize("twelve_hour", [False, True])
@pytest.mark.parametrize("phrase", w.PHRASES)
def test_every_minute_fits_on_a_64_pixel_display(phrase, twelve_hour):
    for hour in range(24):
        for minute in range(60):
            lines = w.display_lines(w.spoken_lines(hour, minute, phrase, twelve_hour))
            assert 1 <= len(lines) <= 2
            assert all(w.text_width(line) <= 64 for line in lines), (hour, minute, lines)


def test_font_comes_from_the_shared_pixel_font_with_swedish_letters():
    glyphs = w._glyphs()
    for ch in "ABCDEFGHIJKLMNOPQRSTUVWXYZÅÄÖ ":
        assert len(glyphs[ch]) == 9
        assert all(len(row) == 5 for row in glyphs[ch])
    assert glyphs["Ä"][0] == ".#.#."


def test_render_draws_text_and_one_corner_dot_per_extra_minute():
    plain = w.render(w.spoken_lines(10, 20))
    assert plain.size == (64, 64)
    assert plain.getbbox() is not None
    assert plain.getpixel((1, 1)) == (0, 0, 0)

    dotted = w.render(w.spoken_lines(10, 23))
    corners = [(1, 1), (61, 1), (61, 61), (1, 61)]
    lit = [dotted.getpixel(c) != (0, 0, 0) for c in corners]
    assert lit == [True, True, True, False]


def test_render_now_uses_the_given_time():
    reading, image = w.render_now("tjugo", 64, datetime.datetime(2026, 11, 21, 14, 31))
    assert reading == w.Reading(("FJORTON", "TRETTIO"), 1, True)
    assert image.size == (64, 64)


def test_neon_glows_on_a_brick_wall():
    reading = w.spoken_lines(10, 23)
    neon = w.render(reading, 64, "neon")
    plain = w.render(reading, 64)
    assert neon.size == (64, 64)
    # The wall shows where the plain clock is black ...
    assert neon.getpixel((32, 1)) != (0, 0, 0)
    # ... the tubes glow around the letters, and the minute dots are drawn.
    x, y = next(
        (x, y)
        for y in range(64)
        for x in range(64)
        if plain.getpixel((x, y)) != (0, 0, 0) and 4 < x < 60 and 4 < y < 60
    )
    assert sum(neon.getpixel((x, y))) > sum(neon.getpixel((32, 1)))
    assert neon.getpixel((61, 1)) != neon.getpixel((1, 61))


def test_font_text_keeps_swedish_letters_and_drops_the_rest():
    assert w.font_text("Sigur Rós – Hoppípolla!") == "SIGUR ROS - HOPPIPOLLA"
    assert w.font_text("Björk & Åsa") == "BJÖRK + ÅSA"
    assert w.font_text("  Don't   stop ") == "DONT STOP"


def test_fit_text_wraps_breaks_and_truncates():
    assert w.fit_text("Ett litet ord", 3) == ["ETT LITET", "ORD"]
    assert w.fit_text("Supercalifragilistic", 3) == ["SUPERCALIF", "RAGILISTIC"]
    assert w.fit_text("one two three four five", 1) == ["ONE TWO."]
    assert w.fit_text("", 3) == []
    assert w.fit_text("x", 0) == []


def test_render_lines_draws_in_the_top_area_only():
    img = w.render_lines([("ABC", True), ("DEF", False)], 64, area_height=32, max_gap=3)
    assert img.size == (64, 64)
    assert img.crop((0, 32, 64, 64)).getbbox() is None
    assert img.crop((0, 0, 64, 32)).getbbox() is not None


def test_font_text_drops_dangling_punctuation():
    assert w.font_text("Takk...") == "TAKK"
    assert w.font_text("- Intro -") == "INTRO"


def test_render_blocks_centers_each_block_in_its_box():
    img = w.render_blocks([([("AB", True)], (32, 32, 32, 32))], 64, max_gap=3)
    box = img.getbbox()
    assert box is not None and box[0] >= 32 and box[1] >= 32


def test_render_blocks_draws_a_round_clock_in_its_box():
    import datetime

    box = (32, 32, 32, 32)
    img = w.render_blocks([], 64, analog=(box, datetime.time(3, 0)))
    bbox = img.getbbox()
    assert bbox is not None and bbox[0] >= 32 and bbox[1] >= 32
    other = w.render_blocks([], 64, analog=(box, datetime.time(9, 0)))
    assert img.tobytes() != other.tobytes()


def test_theme_colors_match_the_clock():
    assert w.theme_colors("plain") == ((150, 110, 60), (255, 196, 110))
    assert w.theme_colors("neon") == ((63, 240, 255), (255, 79, 216))
    assert w.chars_per_line(64) == 10
    assert w.chars_per_line(32) == 5


def test_layout_letter_case_is_chosen_separately_for_header_and_time():
    reading = w.spoken_lines(14, 25, twelve_hour=True)  # FEM I HALV / TRE
    texts = lambda hc, tc: [t for t, *_ in w._layout(reading, 64, hc, tc)]  # noqa: E731
    assert texts("upper", "upper") == ["KLOCKAN ÄR", "FEM I HALV", "TRE"]
    assert texts("sentence", "sentence") == ["Klockan är", "Fem i halv", "tre"]
    assert texts("sentence", "upper") == ["Klockan är", "FEM I HALV", "TRE"]
    assert texts("upper", "sentence") == ["KLOCKAN ÄR", "Fem i halv", "tre"]


def test_every_lower_case_letter_has_a_glyph():
    glyphs = w._glyphs()
    for ch in "abcdefghijklmnopqrstuvwxyzåäö":
        rows = glyphs[ch]
        assert len(rows) in (9, 11) and all(len(r) == 5 for r in rows), ch
        assert any("#" in r for r in rows), ch
    # Descenders only where the letter has one.
    assert {ch for ch in "abcdefghijklmnopqrstuvwxyzåäö" if len(glyphs[ch]) == 11} == set("gjpqy")


def test_sentence_case_renders_differently_from_capitals():
    reading = w.spoken_lines(10, 20)
    upper = w.render(reading, 64)
    sentence = w.render(reading, 64, header_case="sentence", time_case="sentence")
    assert upper.tobytes() != sentence.tobytes()


def test_font_text_can_keep_the_written_case():
    assert w.font_text("Here Comes the Sun") == "HERE COMES THE SUN"
    assert w.font_text("Here Comes the Sun", upper=False) == "Here Comes the Sun"
    assert w.font_text("Björk & Sigur Rós", upper=False) == "Björk + Sigur Ros"
    assert w.fit_text("Ett litet ord", 3, upper=False) == ["Ett litet", "ord"]


def test_render_digits_fits_16x16_and_follows_theme_and_12h():
    import datetime

    from mediainfo.imaging import word_clock

    at = datetime.time(18, 5)
    img = word_clock.render_digits(at)
    assert img.size == (16, 16)
    dim, main = word_clock.theme_colors("plain")
    # Hours in the main color on rows 0-6, minutes dimmer on rows 9-15.
    assert {c for _, c in img.crop((0, 0, 16, 7)).getcolors()} == {main, (0, 0, 0)}
    assert {c for _, c in img.crop((0, 9, 16, 16)).getcolors()} == {dim, (0, 0, 0)}
    assert img.crop((0, 7, 16, 9)).getbbox() is None
    six = word_clock.render_digits(datetime.time(6, 5))
    assert word_clock.render_digits(at, twelve_hour=True).tobytes() == six.tobytes()
    noon = word_clock.render_digits(datetime.time(12, 0))
    midnight = word_clock.render_digits(datetime.time(0, 0), twelve_hour=True)
    assert midnight.tobytes() == noon.tobytes()
    assert word_clock.render_digits(at, "neon").tobytes() != img.tobytes()

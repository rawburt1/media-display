"""Tests for the Pixoo output: HTTP payload construction, scheduling, and
disk-caching of the LED-prepared derivative (see mediainfo/led_image.py for
the pipeline itself, tested in test_led_image.py)."""

from __future__ import annotations

import base64
import io
import datetime
from pathlib import Path
from unittest.mock import patch

import pytest
from PIL import Image

from mediainfo.cache import ImageCache
from mediainfo.config import PixooConfig
from mediainfo.outputs.pixoo import PixooOutput, _save_preview


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _config(**kwargs):
    defaults = dict(enabled=True, ip="192.168.1.32")
    defaults.update(kwargs)
    return PixooConfig(**defaults)


def _cache(tmp_path: Path) -> ImageCache:
    return ImageCache(tmp_path / "cache")


def _now_playing():
    from mediainfo.models import NowPlaying

    return NowPlaying(source="kodi", media_type="music", title="Test")


def _artwork():
    from mediainfo.models import Artwork

    return Artwork(url="http://example.com/art.jpg")


def _solid_image(width=600, height=600, color=(200, 100, 50)):
    return Image.new("RGB", (width, height), color)


def _save_image(path: Path, width=600, height=600, color=(200, 100, 50)) -> Path:
    img = _solid_image(width, height, color)
    img.save(path, format="JPEG")
    return path


# ---------------------------------------------------------------------------
# Optional dependency: opencv-python-headless/numpy (N3 - see
# docs/architecture-usability-review-2026-07.md) are only needed by the
# text-detection stage (mediainfo/text_removal.py's _import_cv2(), lazy and
# already gated behind text_detection_enabled/model_path) - base Pixoo
# output must work fine without either installed. Locks in behavior that
# was already correct (verified by hand before N3's M0/M2), guarding
# against a future eager `import cv2`/`import numpy` creeping into
# pixoo.py or text_removal.py's module level.
#
# A real subprocess, not an in-process sys.modules/builtins.__import__
# patch: by the time this test file's own top-level `from
# mediainfo.outputs.pixoo import PixooOutput` has run, both
# mediainfo.outputs.pixoo and mediainfo.imaging.text_removal are already cached in
# sys.modules, so patching __import__ afterward wouldn't force a real
# re-import - only a fresh interpreter that's never imported them proves
# the module-level import path itself doesn't need cv2/numpy.
# ---------------------------------------------------------------------------


def test_pixoo_output_importable_and_constructible_without_opencv_or_numpy():
    import subprocess
    import sys

    script = (
        "import sys, importlib.abc, importlib.machinery\n"
        "class _Blocker(importlib.abc.MetaPathFinder):\n"
        "    def find_spec(self, name, path, target=None):\n"
        "        if name in ('cv2', 'numpy'):\n"
        "            raise ImportError(f'simulated missing {name}')\n"
        "        return None\n"
        "sys.meta_path.insert(0, _Blocker())\n"
        "from mediainfo.outputs.pixoo import PixooOutput\n"
        "from mediainfo.config import PixooConfig\n"
        "from mediainfo.cache import ImageCache\n"
        "import tempfile\n"
        "cfg = PixooConfig(enabled=True, ip='192.168.1.32', text_detection_enabled=False)\n"
        "out = PixooOutput(cfg, ImageCache(tempfile.mkdtemp()))\n"
        "assert out is not None\n"
        "print('OK')\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 0, result.stderr
    assert "OK" in result.stdout


def test_save_preview_writes_512x512_png(tmp_path):
    img = _solid_image(64, 64)
    path = tmp_path / "preview.png"
    _save_preview(img, path)
    assert path.exists()
    preview = Image.open(path)
    assert preview.size == (512, 512)


def test_save_preview_creates_parent_dirs(tmp_path):
    img = _solid_image(64, 64)
    path = tmp_path / "subdir" / "deep" / "preview.png"
    _save_preview(img, path)
    assert path.exists()


def test_save_preview_uses_nearest_neighbour(tmp_path):
    img = Image.new("RGB", (64, 64), (255, 0, 0))
    path = tmp_path / "preview.png"
    _save_preview(img, path)
    preview = Image.open(path).convert("RGB")
    pixels = [preview.getpixel((x, y)) for x in range(512) for y in range(512)]
    assert all(p[0] == 255 and p[1] == 0 and p[2] == 0 for p in pixels)


def test_save_preview_does_not_raise_on_bad_path(tmp_path):
    img = _solid_image(64, 64)
    ro = tmp_path / "ro"
    ro.mkdir()
    ro.chmod(0o444)
    _save_preview(img, ro / "preview.png")  # must not raise
    ro.chmod(0o755)


# ---------------------------------------------------------------------------
# PixooOutput.update — integration
# ---------------------------------------------------------------------------


def test_update_sends_correct_commands(tmp_path):
    img_path = _save_image(tmp_path / "art.jpg")
    output = PixooOutput(_config(), _cache(tmp_path))

    with patch.object(output, "_post") as mock_post:
        output.update(_now_playing(), _artwork(), img_path)

    assert mock_post.call_count == 5
    commands = [c.args[0]["Command"] for c in mock_post.call_args_list]
    assert commands == [
        "Channel/GetIndex",
        "Channel/SetIndex",
        "Draw/ResetHttpGifId",
        "Draw/SendHttpGif",
        # The first frame clears scrolling text a restart may have left.
        "Draw/ClearHttpText",
    ]


def test_update_sends_64x64_pixels(tmp_path):
    img_path = _save_image(tmp_path / "art.jpg")
    output = PixooOutput(_config(), _cache(tmp_path))

    sent_payloads = []
    with patch.object(output, "_post", side_effect=lambda p: sent_payloads.append(p)):
        output.update(_now_playing(), _artwork(), img_path)

    gif_payload = next(p for p in sent_payloads if p.get("Command") == "Draw/SendHttpGif")
    raw = base64.b64decode(gif_payload["PicData"])
    assert len(raw) == 64 * 64 * 3  # RGB bytes
    assert gif_payload["PicWidth"] == 64


def test_update_forces_custom_channel_before_drawing(tmp_path):
    # A Pixoo accepts Draw/SendHttpGif (200, error_code 0) no matter which
    # channel it's currently showing, but only renders it while on the
    # custom channel - see _CUSTOM_CHANNEL_INDEX. Without this, a device
    # left on Clock/Cloud/Visualizer (its own remote, the Divoom app, or
    # its power-on default) silently never displays what's pushed.
    img_path = _save_image(tmp_path / "art.jpg")
    output = PixooOutput(_config(), _cache(tmp_path))

    with patch.object(output, "_post") as mock_post:
        output.update(_now_playing(), _artwork(), img_path)

    assert mock_post.call_args_list[1].args[0] == {
        "Command": "Channel/SetIndex",
        "SelectIndex": 3,
    }


def test_update_sends_16x16_pixels_when_size_16(tmp_path):
    img_path = _save_image(tmp_path / "art.jpg")
    output = PixooOutput(_config(size=16), _cache(tmp_path))

    sent_payloads = []
    with patch.object(output, "_post", side_effect=lambda p: sent_payloads.append(p)):
        output.update(_now_playing(), _artwork(), img_path)

    gif_payload = next(p for p in sent_payloads if p.get("Command") == "Draw/SendHttpGif")
    raw = base64.b64decode(gif_payload["PicData"])
    assert len(raw) == 16 * 16 * 3  # RGB bytes
    assert gif_payload["PicWidth"] == 16


# ---------------------------------------------------------------------------
# on_idle
# ---------------------------------------------------------------------------


def test_on_idle_sends_correct_commands(tmp_path):
    output = PixooOutput(_config(), _cache(tmp_path))

    with patch.object(output, "_post") as mock_post:
        output.on_idle()

    assert mock_post.call_count == 5
    commands = [c.args[0]["Command"] for c in mock_post.call_args_list]
    assert commands == [
        "Channel/GetIndex",
        "Channel/SetIndex",
        "Draw/ResetHttpGifId",
        "Draw/SendHttpGif",
        # The first frame clears scrolling text a restart may have left.
        "Draw/ClearHttpText",
    ]


def test_on_idle_sends_an_all_black_frame(tmp_path):
    output = PixooOutput(_config(), _cache(tmp_path))

    sent_payloads = []
    with patch.object(output, "_post", side_effect=lambda p: sent_payloads.append(p)):
        output.on_idle()

    gif_payload = next(p for p in sent_payloads if p.get("Command") == "Draw/SendHttpGif")
    raw = base64.b64decode(gif_payload["PicData"])
    assert len(raw) == 64 * 64 * 3
    assert raw == bytes(64 * 64 * 3)
    assert gif_payload["PicWidth"] == 64


def test_on_idle_sends_correctly_sized_frame_for_size_16(tmp_path):
    output = PixooOutput(_config(size=16), _cache(tmp_path))

    sent_payloads = []
    with patch.object(output, "_post", side_effect=lambda p: sent_payloads.append(p)):
        output.on_idle()

    gif_payload = next(p for p in sent_payloads if p.get("Command") == "Draw/SendHttpGif")
    raw = base64.b64decode(gif_payload["PicData"])
    assert len(raw) == 16 * 16 * 3
    assert gif_payload["PicWidth"] == 16


def test_update_saves_preview_when_configured(tmp_path):
    img_path = _save_image(tmp_path / "art.jpg")
    preview_path = tmp_path / "preview.png"
    output = PixooOutput(_config(preview_path=str(preview_path)), _cache(tmp_path))

    with patch.object(output, "_post"):
        output.update(_now_playing(), _artwork(), img_path)

    assert preview_path.exists()
    assert Image.open(preview_path).size == (512, 512)


def test_update_no_preview_when_not_configured(tmp_path):
    img_path = _save_image(tmp_path / "art.jpg")
    output = PixooOutput(_config(), _cache(tmp_path))  # no preview_path

    with patch.object(output, "_post"), patch("mediainfo.outputs.pixoo._save_preview") as mock_prev:
        output.update(_now_playing(), _artwork(), img_path)

    mock_prev.assert_not_called()


def test_update_raises_on_network_error(tmp_path):
    # So the orchestrator's _call_output() can record it for health/
    # alerting - see orchestrator.py:_call_output.
    img_path = _save_image(tmp_path / "art.jpg")
    output = PixooOutput(_config(), _cache(tmp_path))

    with patch.object(output, "_post", side_effect=OSError("connection refused")):
        with pytest.raises(OSError):
            output.update(_now_playing(), _artwork(), img_path)


def test_update_raises_on_bad_image(tmp_path):
    bad_path = tmp_path / "bad.jpg"
    bad_path.write_bytes(b"not an image")
    output = PixooOutput(_config(), _cache(tmp_path))

    with patch.object(output, "_post"):
        with pytest.raises(Exception):
            output.update(_now_playing(), _artwork(), bad_path)


# ---------------------------------------------------------------------------
# Disk caching of the LED-prepared derivative
# ---------------------------------------------------------------------------


def test_update_only_prepares_image_once_for_repeated_calls(tmp_path):
    img_path = _save_image(tmp_path / "art.jpg")
    output = PixooOutput(_config(), _cache(tmp_path))

    with (
        patch.object(output, "_post"),
        patch(
            "mediainfo.imaging.led_render.prepare_led_image", side_effect=_passthrough_prepare
        ) as mock_prepare,
    ):
        output.update(_now_playing(), _artwork(), img_path)
        output.update(_now_playing(), _artwork(), img_path)

    assert mock_prepare.call_count == 1


def test_update_reprocesses_when_settings_change(tmp_path):
    img_path = _save_image(tmp_path / "art.jpg")
    output_a = PixooOutput(_config(palette_size=24), _cache(tmp_path))
    output_b = PixooOutput(_config(palette_size=8), _cache(tmp_path))

    with (
        patch.object(output_a, "_post"),
        patch.object(output_b, "_post"),
        patch(
            "mediainfo.imaging.led_render.prepare_led_image", side_effect=_passthrough_prepare
        ) as mock_prepare,
    ):
        output_a.update(_now_playing(), _artwork(), img_path)
        output_b.update(_now_playing(), _artwork(), img_path)

    assert mock_prepare.call_count == 2


def test_led_derivative_is_cached_as_png_alongside_original(tmp_path):
    img_path = _save_image(tmp_path / "art.jpg")
    output = PixooOutput(_config(size=16), _cache(tmp_path))

    with patch.object(output, "_post"):
        output.update(_now_playing(), _artwork(), img_path)

    cached = list(tmp_path.glob("art_*.png"))
    assert len(cached) == 1
    assert Image.open(cached[0]).size == (16, 16)


def _passthrough_prepare(image, **kwargs):
    from mediainfo.imaging.led_image import prepare_led_image as real_prepare_led_image

    return real_prepare_led_image(image, **kwargs)


def test_pixoo_config_size_defaults_to_64():
    cfg = PixooConfig(enabled=True, ip="192.168.1.32")
    assert cfg.size == 64


def test_pixoo_config_preview_path_defaults_empty():
    cfg = PixooConfig(enabled=True, ip="192.168.1.32")
    assert cfg.preview_path == ""


def test_pixoo_config_led_defaults():
    cfg = PixooConfig(enabled=True, ip="192.168.1.32")
    assert cfg.crop_strategy == "automatic"
    assert cfg.palette_size == 24
    assert cfg.dithering == "none"
    assert cfg.contrast_boost == "medium"
    assert cfg.saturation_boost == "medium"
    assert cfg.dark_image_boost is True
    assert cfg.pixel_art_mode is True


def test_pixoo_config_text_detection_defaults():
    cfg = PixooConfig(enabled=True, ip="192.168.1.32")
    assert cfg.text_detection_enabled is False
    assert cfg.text_detection_model_path == ""
    assert cfg.remove_small_text is True
    assert cfg.preserve_large_logos is True
    assert cfg.text_removal_method == "inpaint"
    assert cfg.max_logo_area_percent == 25.0


def test_text_detection_disabled_by_default_does_not_call_detector(tmp_path):
    img_path = _save_image(tmp_path / "art.jpg")
    output = PixooOutput(_config(), _cache(tmp_path))

    with (
        patch.object(output, "_post"),
        patch("mediainfo.imaging.text_removal.detect_text_regions") as mock_detect,
    ):
        output.update(_now_playing(), _artwork(), img_path)

    mock_detect.assert_not_called()


def test_text_detection_settings_change_the_led_cache_key(tmp_path):
    output_a = PixooOutput(_config(text_detection_enabled=False), _cache(tmp_path))
    output_b = PixooOutput(
        _config(text_detection_enabled=True, text_detection_model_path="/x.pb"), _cache(tmp_path)
    )

    assert output_a._led_cache_key() != output_b._led_cache_key()


def test_only_shows_album_art_for_music():
    assert PixooOutput.music_album_art_only is True


# ---------------------------------------------------------------------------
# Power/brightness scheduling (see display_schedule.py)
# ---------------------------------------------------------------------------


def test_schedule_tick_without_schedule_sends_nothing(tmp_path):
    output = PixooOutput(_config(), _cache(tmp_path))
    with patch("mediainfo.outputs.pixoo.requests.post") as mock_post:
        output.on_schedule_tick()
    mock_post.assert_not_called()


def test_schedule_tick_sends_power_and_brightness_commands(tmp_path):
    import datetime

    output = PixooOutput(
        _config(screen_off_hours="23:00-07:00", brightness_schedule=["20:00-23:00=15"]),
        _cache(tmp_path),
    )
    with patch("mediainfo.outputs.pixoo.requests.post") as mock_post:
        output._scheduler.tick(datetime.time(21, 0))

    payloads = [call.kwargs["json"] for call in mock_post.call_args_list]
    assert {"Command": "Channel/SetBrightness", "Brightness": 15} in payloads
    assert {"Command": "Channel/OnOffScreen", "OnOff": 1} in payloads

    with patch("mediainfo.outputs.pixoo.requests.post") as mock_post:
        output._scheduler.tick(datetime.time(23, 30))
    assert mock_post.call_args.kwargs["json"] == {
        "Command": "Channel/OnOffScreen",
        "OnOff": 0,
    }


# ---------------------------------------------------------------------------
# PixooConfig validation (pydantic dataclass rollout - see
# mediainfo/config/outputs.py)
# ---------------------------------------------------------------------------


def test_config_unknown_field_raises_validation_error():
    import pytest

    with pytest.raises(ValueError, match="no_such_field"):
        PixooConfig(enabled=True, no_such_field="x")


def test_config_coerces_string_int_size():
    cfg = PixooConfig(enabled=True, size="16")
    assert cfg.size == 16
    assert isinstance(cfg.size, int)


def test_config_transforms_default_is_independent_per_instance():
    cfg1 = PixooConfig()
    cfg1.transforms.append({"grayscale": True})
    cfg2 = PixooConfig()
    assert cfg2.transforms == []


# ---------------------------------------------------------------------------
# Idle word clock
# ---------------------------------------------------------------------------


def _idle_now_playing():
    from mediainfo.models import NowPlaying

    return NowPlaying(source="idle", media_type="wallpaper", title="", subtitle="")


def _sent_frames(output, action):
    sent = []
    with patch.object(output, "_post", side_effect=sent.append):
        action()
    return [base64.b64decode(p["PicData"]) for p in sent if p.get("Command") == "Draw/SendHttpGif"]


def test_idle_clock_is_off_by_default(tmp_path):
    output = PixooOutput(_config(), _cache(tmp_path))
    assert _sent_frames(output, output.on_idle) == [bytes(64 * 64 * 3)]


def test_idle_clock_draws_the_word_clock_on_idle(tmp_path):
    from mediainfo.imaging import word_clock

    output = PixooOutput(_config(idle_clock=True), _cache(tmp_path))
    reading = word_clock.spoken_lines(10, 20)
    with patch.object(word_clock, "render_now", return_value=(reading, word_clock.render(reading))):
        frames = _sent_frames(output, output.on_idle)
    assert frames == [word_clock.render(reading).tobytes()]


def test_idle_clock_replaces_idle_wallpapers_but_not_real_artwork(tmp_path):
    img_path = _save_image(tmp_path / "art.jpg")
    output = PixooOutput(_config(idle_clock=True), _cache(tmp_path))
    wallpaper = _sent_frames(
        output, lambda: output.update(_idle_now_playing(), _artwork(), img_path)
    )
    assert len(wallpaper) == 1 and wallpaper[0] != bytes(64 * 64 * 3)
    assert output._clock_showing

    playing = _sent_frames(output, lambda: output.update(_now_playing(), _artwork(), img_path))
    assert len(playing) == 1
    assert not output._clock_showing


def test_idle_clock_redraws_on_tick_only_when_the_reading_changes(tmp_path):
    from mediainfo.imaging import word_clock

    output = PixooOutput(_config(idle_clock=True), _cache(tmp_path))
    first = word_clock.spoken_lines(10, 20)
    second = word_clock.spoken_lines(10, 21)
    readings = iter([first, first, second])

    def fake_render_now(phrase, size, theme, twelve_hour, header_case, time_case):
        reading = next(readings)
        return reading, word_clock.render(reading, size)

    with patch.object(word_clock, "render_now", side_effect=fake_render_now):
        assert len(_sent_frames(output, output.on_idle)) == 1
        assert _sent_frames(output, output.on_schedule_tick) == []
        assert len(_sent_frames(output, output.on_schedule_tick)) == 1


def test_idle_clock_tick_does_nothing_while_media_plays(tmp_path):
    output = PixooOutput(_config(idle_clock=True), _cache(tmp_path))
    assert _sent_frames(output, output.on_schedule_tick) == []


def test_idle_clock_tick_survives_an_unreachable_pixoo(tmp_path):
    import requests

    output = PixooOutput(_config(idle_clock=True), _cache(tmp_path))
    output._clock_showing = True
    with patch.object(output, "_post", side_effect=requests.ConnectionError("down")):
        output.on_schedule_tick()
        output.on_schedule_tick()
    assert output._clock_drawn is None  # retried on the next tick


def test_idle_clock_shows_digits_on_the_16x16_frame(tmp_path):
    from mediainfo.imaging import word_clock

    output = PixooOutput(_config(idle_clock=True, size=16), _cache(tmp_path))
    output._now = lambda: datetime.datetime(2026, 1, 1, 18, 5, 10)
    expected = word_clock.render_digits(datetime.time(18, 5)).tobytes()
    assert _sent_frames(output, output.on_idle) == [expected]
    # Redrawn when the minute changes, not before.
    output._now = lambda: datetime.datetime(2026, 1, 1, 18, 5, 50)
    assert _sent_frames(output, output.on_schedule_tick) == []
    output._now = lambda: datetime.datetime(2026, 1, 1, 18, 6)
    assert len(_sent_frames(output, output.on_schedule_tick)) == 1
    # Real artwork takes over again.
    img_path = _save_image(tmp_path / "art.jpg")
    assert len(_sent_frames(output, lambda: output.update(_now_playing(), _artwork(), img_path)))
    assert not output._clock_showing
    assert _sent_frames(output, output.on_schedule_tick) == []


def test_16x16_frame_stays_black_on_idle_without_idle_clock(tmp_path):
    output = PixooOutput(_config(size=16), _cache(tmp_path))
    assert _sent_frames(output, output.on_idle) == [bytes(16 * 16 * 3)]


def test_idle_clock_is_ignored_on_other_small_sizes(tmp_path):
    output = PixooOutput(_config(idle_clock=True, size=32), _cache(tmp_path))
    assert _sent_frames(output, output.on_idle) == [bytes(32 * 32 * 3)]


def test_unknown_idle_clock_phrase_falls_back_to_tjugo(tmp_path):
    output = PixooOutput(_config(idle_clock=True, idle_clock_phrase="x"), _cache(tmp_path))
    assert output._clock_phrase == "tjugo"


def test_idle_clock_theme_is_passed_to_the_renderer(tmp_path):
    from mediainfo.imaging import word_clock

    output = PixooOutput(_config(idle_clock=True, idle_clock_theme="neon"), _cache(tmp_path))
    reading = word_clock.spoken_lines(10, 20)
    with patch.object(
        word_clock, "render_now", return_value=(reading, word_clock.render(reading))
    ) as render_now:
        _sent_frames(output, output.on_idle)
    assert render_now.call_args.kwargs["theme"] == "neon"
    assert render_now.call_args.kwargs["twelve_hour"] is False


def test_idle_clock_12h_is_passed_to_the_renderer(tmp_path):
    from mediainfo.imaging import word_clock

    output = PixooOutput(_config(idle_clock=True, idle_clock_12h=True), _cache(tmp_path))
    reading = word_clock.spoken_lines(14, 25, twelve_hour=True)
    with patch.object(
        word_clock, "render_now", return_value=(reading, word_clock.render(reading))
    ) as render_now:
        _sent_frames(output, output.on_idle)
    assert render_now.call_args.kwargs["twelve_hour"] is True


def test_unknown_idle_clock_theme_falls_back_to_plain(tmp_path):
    output = PixooOutput(_config(idle_clock=True, idle_clock_theme="x"), _cache(tmp_path))
    assert output._clock_theme == "plain"


# ---------------------------------------------------------------------------
# Alternating artwork and word clock while playing
# ---------------------------------------------------------------------------


class _Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def _alternating(tmp_path, seconds=60, **kwargs):
    from mediainfo.imaging import word_clock

    output = PixooOutput(
        _config(playing_clock_alternate_seconds=seconds, **kwargs), _cache(tmp_path)
    )
    clock = _Clock()
    output._monotonic = clock
    reading = word_clock.spoken_lines(10, 20)
    clock_frame = word_clock.render(reading).tobytes()
    render = patch.object(
        word_clock, "render_now", return_value=(reading, word_clock.render(reading))
    )
    return output, clock, clock_frame, render


def test_alternation_is_off_by_default(tmp_path):
    img_path = _save_image(tmp_path / "art.jpg")
    output = PixooOutput(_config(), _cache(tmp_path))
    _sent_frames(output, lambda: output.update(_now_playing(), _artwork(), img_path))
    output._monotonic = lambda: 10_000.0  # however long it plays
    assert _sent_frames(output, output.on_schedule_tick) == []
    assert not output._clock_showing


def test_alternation_switches_between_artwork_and_clock(tmp_path):
    img_path = _save_image(tmp_path / "art.jpg")
    output, clock, clock_frame, render = _alternating(tmp_path)
    with render:
        art = _sent_frames(output, lambda: output.update(_now_playing(), _artwork(), img_path))
        assert len(art) == 1 and art[0] != clock_frame

        clock.now += 59
        assert _sent_frames(output, output.on_schedule_tick) == []

        clock.now += 1
        assert _sent_frames(output, output.on_schedule_tick) == [clock_frame]
        # Same reading - no redraw mid-clock-half.
        clock.now += 30
        assert _sent_frames(output, output.on_schedule_tick) == []

        clock.now += 30
        assert _sent_frames(output, output.on_schedule_tick) == art

        clock.now += 60
        assert _sent_frames(output, output.on_schedule_tick) == [clock_frame]


def test_alternation_works_without_idle_clock(tmp_path):
    img_path = _save_image(tmp_path / "art.jpg")
    output, clock, clock_frame, render = _alternating(tmp_path, idle_clock=False)
    with render:
        _sent_frames(output, lambda: output.update(_now_playing(), _artwork(), img_path))
        clock.now += 60
        assert _sent_frames(output, output.on_schedule_tick) == [clock_frame]


def test_alternation_new_item_shows_its_artwork_at_once(tmp_path):
    from mediainfo.models import NowPlaying

    img_path = _save_image(tmp_path / "art.jpg")
    output, clock, clock_frame, render = _alternating(tmp_path)
    with render:
        _sent_frames(output, lambda: output.update(_now_playing(), _artwork(), img_path))
        clock.now += 60
        _sent_frames(output, output.on_schedule_tick)  # now on the clock
        other = NowPlaying(source="kodi", media_type="movie", title="Other")
        assert len(_sent_frames(output, lambda: output.update(other, _artwork(), img_path))) == 1
        assert not output._clock_showing
        clock.now += 59
        assert _sent_frames(output, output.on_schedule_tick) == []


def test_alternation_same_item_update_waits_for_the_clock_half(tmp_path):
    img_path = _save_image(tmp_path / "art.jpg")
    output, clock, clock_frame, render = _alternating(tmp_path)
    with render:
        _sent_frames(output, lambda: output.update(_now_playing(), _artwork(), img_path))
        clock.now += 60
        _sent_frames(output, output.on_schedule_tick)
        # Image rotation for the same item mid-clock - stored, not shown.
        assert (
            _sent_frames(output, lambda: output.update(_now_playing(), _artwork(), img_path)) == []
        )
        assert output._clock_showing


def test_alternation_stops_when_playback_stops(tmp_path):
    img_path = _save_image(tmp_path / "art.jpg")
    output, clock, clock_frame, render = _alternating(tmp_path)
    with render:
        _sent_frames(output, lambda: output.update(_now_playing(), _artwork(), img_path))
        clock.now += 60
        _sent_frames(output, output.on_schedule_tick)
        assert _sent_frames(output, output.on_idle) == [bytes(64 * 64 * 3)]
        clock.now += 600
        assert _sent_frames(output, output.on_schedule_tick) == []


def test_alternation_failed_flip_is_retried_next_tick(tmp_path):
    import requests

    img_path = _save_image(tmp_path / "art.jpg")
    output, clock, clock_frame, render = _alternating(tmp_path)
    with render:
        _sent_frames(output, lambda: output.update(_now_playing(), _artwork(), img_path))
        clock.now += 60
        _sent_frames(output, output.on_schedule_tick)  # clock half
        clock.now += 60
        with patch.object(output, "_post", side_effect=requests.ConnectionError("down")):
            output.on_schedule_tick()  # must not raise
        assert len(_sent_frames(output, output.on_schedule_tick)) == 1
        assert not output._clock_showing


def test_alternation_is_ignored_on_the_16x16_frame(tmp_path):
    output = PixooOutput(_config(playing_clock_alternate_seconds=60, size=16), _cache(tmp_path))
    assert output._alternate_seconds == 0


# ---------------------------------------------------------------------------
# music_layout: split
# ---------------------------------------------------------------------------


_NOON = datetime.time(12, 0)


def _music(title="Hoppípolla", artist="Sigur Rós"):
    from mediainfo.models import NowPlaying

    return NowPlaying(source="sonos", media_type="music", title=title, subtitle=artist)


def test_music_layout_defaults_to_full(tmp_path):
    img_path = _save_image(tmp_path / "art.jpg")
    full = PixooOutput(_config(), _cache(tmp_path))
    frames = _sent_frames(full, lambda: full.update(_music(), _artwork(), img_path))
    assert frames == [full._led_image(img_path, 64).tobytes()]


def test_music_layout_split_puts_text_on_top_and_art_bottom_left(tmp_path):
    from mediainfo.imaging import word_clock

    img_path = _save_image(tmp_path / "art.jpg", color=(200, 100, 50))
    output = PixooOutput(_config(music_layout="split"), _cache(tmp_path))
    with patch.object(word_clock, "render_blocks", wraps=word_clock.render_blocks) as render_blocks:
        frames = _sent_frames(output, lambda: output.update(_music(), _artwork(), img_path))
    assert render_blocks.call_args.args[0][0][0] == [("SIGUR ROS", True), ("HOPPIPOLLA", False)]
    img = Image.frombytes("RGB", (64, 64), frames[0])
    quarter = output._led_image(img_path, 32)
    assert img.crop((0, 32, 32, 64)).tobytes() == quarter.tobytes()
    assert img.crop((0, 0, 64, 32)).getbbox() is not None  # text drawn
    assert img.crop((32, 32, 64, 64)).getbbox() is not None  # the round clock


def _at(hour, minute):
    import datetime

    return lambda: datetime.datetime(2026, 12, 16, hour, minute, 30)


def test_music_layout_split_draws_a_round_clock_bottom_right(tmp_path):
    import datetime

    img_path = _save_image(tmp_path / "art.jpg")
    output = PixooOutput(_config(music_layout="split"), _cache(tmp_path))
    ten, _ = output._split_music_frame(_music(), img_path, datetime.time(10, 0))
    quarter_past, _ = output._split_music_frame(_music(), img_path, datetime.time(10, 15))
    assert ten.crop((32, 32, 64, 64)).getbbox() is not None
    assert ten.crop((32, 32, 64, 64)).tobytes() != quarter_past.crop((32, 32, 64, 64)).tobytes()
    # Only the clock quarter differs.
    assert ten.crop((0, 0, 64, 32)).tobytes() == quarter_past.crop((0, 0, 64, 32)).tobytes()


def test_music_layout_split_redraws_when_the_minute_changes(tmp_path):
    img_path = _save_image(tmp_path / "art.jpg")
    output = PixooOutput(_config(music_layout="split"), _cache(tmp_path))
    output._now = _at(10, 0)
    assert len(_sent_frames(output, lambda: output.update(_music(), _artwork(), img_path))) == 1
    assert _sent_frames(output, output.on_schedule_tick) == []
    output._now = _at(10, 1)
    assert len(_sent_frames(output, output.on_schedule_tick)) == 1
    assert _sent_frames(output, output.on_schedule_tick) == []


def test_music_layout_split_keeps_the_round_clock_current_when_alternating(tmp_path):
    img_path = _save_image(tmp_path / "art.jpg")
    output, clock, clock_frame, render = _alternating(tmp_path, music_layout="split")
    output._now = _at(10, 0)
    with render:
        first = _sent_frames(output, lambda: output.update(_music(), _artwork(), img_path))
        output._now = _at(10, 1)
        clock.now += 30
        second = _sent_frames(output, output.on_schedule_tick)
        assert len(second) == 1 and second != first
        clock.now += 30
        assert _sent_frames(output, output.on_schedule_tick) == [clock_frame]
        output._now = _at(10, 3)
        clock.now += 60
        third = _sent_frames(output, output.on_schedule_tick)
        assert len(third) == 1 and third != second


def test_music_layout_split_leaves_movies_full_screen(tmp_path):
    from mediainfo.models import NowPlaying

    img_path = _save_image(tmp_path / "art.jpg")
    output = PixooOutput(_config(music_layout="split"), _cache(tmp_path))
    movie = NowPlaying(source="kodi", media_type="movie", title="Matrix")
    frames = _sent_frames(output, lambda: output.update(movie, _artwork(), img_path))
    assert frames == [output._led_image(img_path, 64).tobytes()]


def test_music_layout_split_shares_lines_between_artist_and_title(tmp_path):
    from mediainfo.imaging import word_clock

    img_path = _save_image(tmp_path / "art.jpg")
    output = PixooOutput(_config(music_layout="split"), _cache(tmp_path))
    with patch.object(word_clock, "render_blocks", wraps=word_clock.render_blocks) as render_blocks:
        _, texts = output._split_music_frame(_music("Ett litet ord", "Kent"), img_path, _NOON)
        long_title = render_blocks.call_args.args[0][0][0]
        output._split_music_frame(_music("Hej", "Electric Light"), img_path, _NOON)
        long_artist = render_blocks.call_args.args[0][0][0]
        output._split_music_frame(_music("Untitled", ""), img_path, _NOON)
        no_artist = render_blocks.call_args.args[0][0][0]
    assert texts == []
    assert long_title == [("KENT", True), ("ETT LITET", False), ("ORD", False)]
    assert long_artist == [("ELECTRIC", True), ("LIGHT", True), ("HEJ", False)]
    assert no_artist == [("UNTITLED", False)]


def test_music_layout_split_scrolls_artist_and_title_that_do_not_fit(tmp_path):
    from mediainfo.imaging import word_clock

    img_path = _save_image(tmp_path / "art.jpg")
    output = PixooOutput(_config(music_layout="split"), _cache(tmp_path))
    song = _music("Bohemian Rhapsody", "Electric Light Orchestra")
    image, texts = output._split_music_frame(song, img_path, _NOON)
    dim, main = word_clock.theme_colors("plain")
    assert texts == [("ELECTRIC LIGHT ORCHESTRA", 2, dim), ("BOHEMIAN RHAPSODY", 16, main)]
    assert image.crop((0, 0, 64, 32)).getbbox() is None  # top half left to the Pixoo
    # A single word too long for a line scrolls rather than breaking.
    _, texts = output._split_music_frame(
        _music("Hoppípolla", "Supercalifragilistic"), img_path, _NOON
    )
    assert len(texts) == 2
    _, texts = output._split_music_frame(_music("Supercalifragilistic", ""), img_path, _NOON)
    assert texts == [("SUPERCALIFRAGILISTIC", 9, main)]


def test_scrolling_text_is_sent_after_the_frame_and_cleared_later(tmp_path):
    img_path = _save_image(tmp_path / "art.jpg")
    output = PixooOutput(_config(music_layout="split"), _cache(tmp_path))
    sent, post = _device()
    with patch.object(output, "_post", side_effect=post):
        output.update(_music("Bohemian Rhapsody", "Electric Light Orchestra"), _artwork(), img_path)
    commands = [p["Command"] for p in sent]
    assert commands[-4:] == [
        "Draw/SendHttpGif",
        "Draw/ClearHttpText",
        "Draw/SendHttpText",
        "Draw/SendHttpText",
    ]
    text = sent[-1]
    assert text["TextString"] == "BOHEMIAN RHAPSODY"
    assert text["color"] == "#FFC46E" and text["font"] == 2 and text["TextWidth"] == 64
    assert text["TextId"] == 2 and sent[-2]["TextId"] == 1
    assert text["align"] == 2  # centered

    # A frame without text clears it - once.
    sent.clear()
    with patch.object(output, "_post", side_effect=post):
        output.update(_music("Hej", "Kent"), _artwork(), img_path)
        output.on_idle()
    commands = [p["Command"] for p in sent]
    assert commands.count("Draw/ClearHttpText") == 1
    assert "Draw/SendHttpText" not in commands


def test_music_layout_split_is_ignored_on_the_16x16_frame(tmp_path):
    output = PixooOutput(_config(music_layout="split", size=16), _cache(tmp_path))
    assert output._music_layout == "full"


# ---------------------------------------------------------------------------
# music_layout: banner
# ---------------------------------------------------------------------------


def test_music_layout_banner_fills_the_screen_with_a_dark_banner_on_top(tmp_path):
    from mediainfo.imaging import word_clock

    img_path = _save_image(tmp_path / "art.jpg", color=(200, 100, 50))
    output = PixooOutput(_config(music_layout="banner"), _cache(tmp_path))
    sent, post = _device()
    with patch.object(output, "_post", side_effect=post):
        output.update(_music("Ett litet ord", "Kent"), _artwork(), img_path)
    frame = next(p for p in sent if p["Command"] == "Draw/SendHttpGif")
    img = Image.frombytes("RGB", (64, 64), base64.b64decode(frame["PicData"]))
    art = output._led_image(img_path, 64)
    # The album art fills the screen below the banner...
    assert img.crop((0, 29, 64, 64)).tobytes() == art.crop((0, 29, 64, 64)).tobytes()
    # ...and shows darkened behind it.
    r, g, b = img.getpixel((10, 10))
    ar, ag, ab = art.getpixel((10, 10))
    assert (r, g, b) == (int(ar * 0.25), int(ag * 0.25), int(ab * 0.25))
    dim, main = word_clock.theme_colors("plain")
    texts = [
        (p["TextString"], p["y"], p["color"]) for p in sent if p["Command"] == "Draw/SendHttpText"
    ]
    hexed = ["#{:02X}{:02X}{:02X}".format(*c) for c in (dim, main)]
    assert texts == [("KENT", 2, hexed[0]), ("ETT LITET ORD", 16, hexed[1])]


def test_music_layout_banner_keeps_case_and_handles_a_missing_artist(tmp_path):
    from mediainfo.imaging import word_clock

    img_path = _save_image(tmp_path / "art.jpg")
    output = PixooOutput(
        _config(music_layout="banner", music_text_case="written"), _cache(tmp_path)
    )
    _, texts = output._banner_music_frame(_music("Ett litet ord", "Kent"), img_path)
    assert [t[0] for t in texts] == ["Kent", "Ett litet ord"]
    _, texts = output._banner_music_frame(_music("Untitled", ""), img_path)
    assert texts == [("Untitled", 9, word_clock.theme_colors("plain")[1])]


def test_music_layout_banner_does_not_redraw_on_ticks(tmp_path):
    img_path = _save_image(tmp_path / "art.jpg")
    output = PixooOutput(_config(music_layout="banner"), _cache(tmp_path))
    output._now = _at(10, 0)
    assert len(_sent_frames(output, lambda: output.update(_music(), _artwork(), img_path))) == 1
    output._now = _at(10, 1)
    assert _sent_frames(output, output.on_schedule_tick) == []


def test_music_layout_banner_leaves_movies_full_screen(tmp_path):
    from mediainfo.models import NowPlaying

    img_path = _save_image(tmp_path / "art.jpg")
    output = PixooOutput(_config(music_layout="banner"), _cache(tmp_path))
    movie = NowPlaying(source="kodi", media_type="movie", title="Matrix")
    frames = _sent_frames(output, lambda: output.update(movie, _artwork(), img_path))
    assert frames == [output._led_image(img_path, 64).tobytes()]


def test_music_layout_banner_is_ignored_on_the_16x16_frame(tmp_path):
    output = PixooOutput(_config(music_layout="banner", size=16), _cache(tmp_path))
    assert output._music_layout == "full"


# ---------------------------------------------------------------------------
# music_layout: caption
# ---------------------------------------------------------------------------


def test_music_layout_caption_centers_small_art_with_text_below(tmp_path):
    img_path = _save_image(tmp_path / "art.jpg", color=(200, 100, 50))
    output = PixooOutput(_config(music_layout="caption"), _cache(tmp_path))
    frames = _sent_frames(
        output, lambda: output.update(_music("Urgent", "Foreigner"), _artwork(), img_path)
    )
    assert len(frames) == 1  # short names: a still picture
    img = Image.frombytes("RGB", (64, 64), frames[0])
    art = output._led_image(img_path, 48)
    assert img.crop((8, 0, 56, 48)).tobytes() == art.tobytes()
    # Black on either side of the art and between it and the text.
    assert img.crop((0, 0, 8, 48)).getbbox() is None
    assert img.crop((56, 0, 64, 48)).getbbox() is None
    assert img.crop((0, 48, 64, 50)).getbbox() is None
    # Artist: grey, 5 rows; title: white, 7 rows at the bottom.
    artist = img.crop((0, 50, 64, 55))
    title = img.crop((0, 57, 64, 64))
    assert set(artist.getdata()) == {(0, 0, 0), (150, 150, 150)}
    assert set(title.getdata()) == {(0, 0, 0), (255, 255, 255)}
    assert artist.getbbox()[1] == 0 and artist.getbbox()[3] == 5
    assert title.getbbox()[1] == 0 and title.getbbox()[3] == 7
    assert img.crop((0, 55, 64, 57)).getbbox() is None  # no marks in URGENT


def test_music_layout_caption_scrolls_long_names_as_a_looping_animation(tmp_path):
    img_path = _save_image(tmp_path / "art.jpg")
    output = PixooOutput(_config(music_layout="caption"), _cache(tmp_path))
    sent, post = _device()
    song = _music("Go Your Own Way (Remastered)", "Fleetwood Mac")
    with patch.object(output, "_post", side_effect=post):
        output.update(song, _artwork(), img_path)
    gifs = [p for p in sent if p["Command"] == "Draw/SendHttpGif"]
    assert 1 < len(gifs) <= 40
    assert [p["PicOffset"] for p in gifs] == list(range(len(gifs)))
    assert {p["PicNum"] for p in gifs} == {len(gifs)}
    assert len({p["PicID"] for p in gifs}) == 1
    assert len({p["PicSpeed"] for p in gifs}) == 1 and gifs[0]["PicSpeed"] > 0
    frames = [Image.frombytes("RGB", (64, 64), base64.b64decode(p["PicData"])) for p in gifs]
    titles = {f.crop((0, 55, 64, 64)).tobytes() for f in frames}
    assert len(titles) == len(frames)  # the title moves every frame
    # The short artist stands still; the art never moves.
    assert len({f.crop((0, 0, 64, 55)).tobytes() for f in frames}) == 1
    assert "Draw/SendHttpText" not in [p["Command"] for p in sent]


def test_music_layout_caption_draws_swedish_letters_and_handles_no_artist(tmp_path):
    from mediainfo.imaging import small_font

    img_path = _save_image(tmp_path / "art.jpg")
    output = PixooOutput(_config(music_layout="caption"), _cache(tmp_path))
    image = output._caption_music_frame(_music("Hej", "Åsa"), img_path)
    assert isinstance(image, Image.Image)
    assert image.crop((0, 49, 64, 50)).getbbox() is not None  # Å's ring above the artist
    assert small_font.normalize("Beyoncé & Jay-Z!") == "BEYONCE & JAY-Z!"
    image = output._caption_music_frame(_music("Untitled", ""), img_path)
    assert isinstance(image, Image.Image)
    assert image.crop((0, 48, 64, 55)).getbbox() is None


def test_music_layout_caption_is_ignored_on_the_16x16_frame(tmp_path):
    output = PixooOutput(_config(music_layout="caption", size=16), _cache(tmp_path))
    assert output._music_layout == "full"


# ---------------------------------------------------------------------------
# music_layout: slides
# ---------------------------------------------------------------------------


def test_music_layout_slides_loops_12_seconds_of_art_and_4_of_text(tmp_path):
    img_path = _save_image(tmp_path / "art.jpg", color=(200, 100, 50))
    output = PixooOutput(_config(music_layout="slides"), _cache(tmp_path))
    sent, post = _device()
    with patch.object(output, "_post", side_effect=post):
        output.update(_music("Urgent", "Foreigner"), _artwork(), img_path)
    gifs = [p for p in sent if p["Command"] == "Draw/SendHttpGif"]
    assert [p["PicOffset"] for p in gifs] == [0, 1, 2, 3]
    assert {p["PicNum"] for p in gifs} == {4} and {p["PicSpeed"] for p in gifs} == {4000}
    frames = [base64.b64decode(p["PicData"]) for p in gifs]
    cover = output._led_image(img_path, 64).tobytes()
    assert frames[:3] == [cover] * 3
    text = Image.frombytes("RGB", (64, 64), frames[3])
    assert text.getpixel((0, 0)) == (0, 0, 0) and text.getbbox() is not None
    assert "Draw/SendHttpText" not in [p["Command"] for p in sent]


def test_music_layout_slides_colors_text_from_the_cover(tmp_path):
    from mediainfo.outputs.pixoo import _text_colors

    two = Image.new("RGB", (64, 64), (200, 30, 30))
    two.paste((20, 40, 160), (0, 0, 64, 20))
    title, artist = _text_colors(two)
    assert title[0] > title[2] and max(title) >= 200  # red, brightened
    assert artist[2] > artist[0] and max(artist) >= 200  # blue, brightened
    # One color: the artist gets a dimmer shade of it.
    title, artist = _text_colors(Image.new("RGB", (64, 64), (30, 160, 30)))
    assert max(title) >= 200 and artist == tuple(c * 3 // 5 for c in title)
    # No real color: white and grey.
    assert _text_colors(Image.new("RGB", (64, 64), (90, 90, 90))) == (
        (255, 255, 255),
        (150, 150, 150),
    )


def test_music_layout_slides_wraps_long_names_on_the_text_slide(tmp_path):
    from mediainfo.imaging import word_clock

    img_path = _save_image(tmp_path / "art.jpg")
    output = PixooOutput(_config(music_layout="slides"), _cache(tmp_path))
    song = _music("Go Your Own Way (Remastered)", "Fleetwood Mac")
    with patch.object(word_clock, "draw_text", wraps=word_clock.draw_text) as draw:
        frames, _ = output._slides_music_frames(song, img_path)
    lines = [c.args[1] for c in draw.call_args_list]
    assert lines == ["FLEETWOOD", "MAC", "GO YOUR", "OWN WAY", "REMASTERED"]
    tops = [c.args[3] for c in draw.call_args_list]
    assert tops[0] >= 0 and tops[-1] + 9 <= 64
    # Written case keeps the names' own capitals.
    output = PixooOutput(
        _config(music_layout="slides", music_text_case="written"), _cache(tmp_path)
    )
    with patch.object(word_clock, "draw_text", wraps=word_clock.draw_text) as draw:
        output._slides_music_frames(_music("Urgent", "Foreigner"), img_path)
    assert [c.args[1] for c in draw.call_args_list] == ["Foreigner", "Urgent"]


def test_music_layout_slides_is_ignored_on_the_16x16_frame(tmp_path):
    output = PixooOutput(_config(music_layout="slides", size=16), _cache(tmp_path))
    assert output._music_layout == "full"


# ---------------------------------------------------------------------------
# Animations fetched by the Pixoo as a GIF (server_host)
# ---------------------------------------------------------------------------


def test_animations_are_pushed_frame_by_frame_without_server_host(tmp_path):
    output = PixooOutput(_config(music_layout="slides"), _cache(tmp_path))
    assert output.serves_http is False
    img_path = _save_image(tmp_path / "art.jpg")
    sent, post = _device()
    with patch.object(output, "_post", side_effect=post):
        output.update(_music("Urgent", "Foreigner"), _artwork(), img_path)
    commands = [p["Command"] for p in sent]
    assert commands.count("Draw/SendHttpGif") == 4
    assert "Device/PlayTFGif" not in commands


def _gif_output(tmp_path, **kwargs):
    from flask import Flask

    output = PixooOutput(
        _config(server_host="192.168.1.40", **kwargs), _cache(tmp_path), http_port=8090
    )
    assert output.serves_http is True
    app = Flask(__name__)
    app.register_blueprint(output.build_http_blueprint("/pixoo"), url_prefix="/pixoo")
    return output, app.test_client()


def test_animations_are_fetched_by_the_pixoo_as_a_gif_with_server_host(tmp_path):
    output, client = _gif_output(tmp_path, music_layout="slides")
    img_path = _save_image(tmp_path / "art.jpg", color=(200, 100, 50))
    sent, post = _device()
    with patch.object(output, "_post", side_effect=post):
        output.update(_music("Urgent", "Foreigner"), _artwork(), img_path)
    commands = [p["Command"] for p in sent]
    assert "Draw/SendHttpGif" not in commands
    play = next(p for p in sent if p["Command"] == "Device/PlayTFGif")
    assert play["FileType"] == 2
    prefix = "http://192.168.1.40:8090/pixoo/gif/"
    assert play["FileName"].startswith(prefix) and play["FileName"].endswith(".gif")

    response = client.get(play["FileName"][len("http://192.168.1.40:8090") :])
    assert response.status_code == 200 and response.mimetype == "image/gif"
    gif = Image.open(io.BytesIO(response.data))
    # 12 s of art, then 4 s of text, in frames of a second: the Pixoo cuts
    # longer ones short.
    durations = []
    for index in range(gif.n_frames):
        gif.seek(index)
        durations.append(gif.info["duration"])
    assert durations == [1000] * 16
    gif.seek(0)
    assert gif.convert("RGB").tobytes() == output._led_image(img_path, 64).tobytes()
    assert client.get("/pixoo/gif/unknown.gif").status_code == 404


def test_caption_scrolls_one_pixel_per_frame_as_a_fetched_gif(tmp_path):
    from mediainfo.imaging import word_clock

    output, _ = _gif_output(tmp_path, music_layout="caption")
    img_path = _save_image(tmp_path / "art.jpg")
    title = "Go Your Own Way (Remastered)"
    frames, speed = output._caption_music_frame(_music(title, "Fleetwood Mac"), img_path)
    loop = word_clock.text_width(word_clock.font_text(title)) + 16
    assert len(frames) == loop > 40 and speed == 50
    # The still pictures don't change: short names, one frame.
    image = output._caption_music_frame(_music("Urgent", "Foreigner"), img_path)
    assert isinstance(image, Image.Image)


def test_a_still_picture_is_still_pushed_directly_with_server_host(tmp_path):
    output, _ = _gif_output(tmp_path)
    img_path = _save_image(tmp_path / "art.jpg")
    sent, post = _device()
    with patch.object(output, "_post", side_effect=post):
        output.update(_music(), _artwork(), img_path)
    commands = [p["Command"] for p in sent]
    assert commands.count("Draw/SendHttpGif") == 1 and "Device/PlayTFGif" not in commands


def test_server_host_is_ignored_on_the_16x16_frame(tmp_path):
    output = PixooOutput(_config(server_host="192.168.1.40", size=16), _cache(tmp_path))
    assert output.serves_http is False


def test_unknown_music_layout_falls_back_to_full(tmp_path):
    output = PixooOutput(_config(music_layout="x"), _cache(tmp_path))
    assert output._music_layout == "full"


# ---------------------------------------------------------------------------
# music_layout / movie_layout / episode_layout: info
# ---------------------------------------------------------------------------


def _playing(media_type, title, subtitle="", **kwargs):
    from mediainfo.models import NowPlaying

    return NowPlaying(
        source="kodi", media_type=media_type, title=title, subtitle=subtitle, **kwargs
    )


@pytest.mark.parametrize(
    "item, texts",
    [
        (_playing("music", "Urgent", "Foreigner", album="4"), ["Foreigner", "Urgent", "4"]),
        (_playing("music", "Urgent", artist="Foreigner"), ["Foreigner", "Urgent", ""]),
        (_playing("movie", "Alien", "Some app", year=1979), ["Alien", "1979"]),
        (_playing("movie", "Alien"), ["Alien", ""]),
        (_playing("episode", "Lost", "S01E02 - Pilot - 2"), ["Lost", "Pilot - 2", "s01e02"]),
        (_playing("episode", "Lost", "S01E02 - "), ["Lost", "", "s01e02"]),
        (_playing("episode", "Lost", "S01E123"), ["Lost", "", "s01e123"]),
        (_playing("episode", "Lost", "Pilot"), ["Lost", "Pilot", ""]),
        (_playing("episode", "Lost"), ["Lost", "", ""]),
    ],
)
def test_info_texts(item, texts):
    from mediainfo.outputs.pixoo import _info_texts

    assert _info_texts(item) == texts


def _info_lines(output, item, img_path):
    """The distinct lines the info layout draws, and its frames."""
    from mediainfo.imaging import word_clock

    with patch.object(word_clock, "draw_text", wraps=word_clock.draw_text) as draw:
        image = output._info_frames(item, img_path)
    return list(dict.fromkeys(c.args[1] for c in draw.call_args_list)), image


@pytest.mark.parametrize(
    "item",
    [
        _playing("music", "Urgent", "Foreigner", album="4"),
        _playing("movie", "Alien", year=1979),
        _playing("episode", "Lost", "S01E02 - Pilot"),
    ],
)
def test_info_layout_is_chosen_per_media_type(tmp_path, item):
    img_path = _save_image(tmp_path / "art.jpg")
    for media_type in ("music", "movie", "episode"):
        output = PixooOutput(_config(**{f"{media_type}_layout": "info"}), _cache(tmp_path))
        frames = _sent_frames(output, lambda: output.update(item, _artwork(), img_path))
        cover = output._led_image(img_path, 64).tobytes()
        if media_type == item.media_type:
            assert frames[:3] == [cover] * 3 and len(frames) == 4 and frames[3] != cover
        else:
            assert frames == [cover]


def test_info_layout_scrolls_long_names_once_round_in_the_gif(tmp_path):
    from mediainfo.imaging import word_clock

    output, _ = _gif_output(tmp_path, episode_layout="info")
    img_path = _save_image(tmp_path / "art.jpg")
    name = "The Long and Winding Episode"
    lines, (frames, speed) = _info_lines(
        output, _playing("episode", "Lost", f"S01E02 - {name}"), img_path
    )
    assert lines == ["LOST", name.upper(), "S01E02"]
    loop = word_clock.text_width(name) + 16
    # 12 s of art, 1.5 s still, one pixel per frame all the way round, 1.5 s still.
    assert speed == 50 and len(frames) == 240 + 30 + (loop - 1) + 30
    text = [f.tobytes() for f in frames[240:]]
    assert text[0] == text[29] == text[-1] and text[30] != text[0]


def test_info_layout_stands_still_when_names_fit(tmp_path):
    output, _ = _gif_output(tmp_path, movie_layout="info")
    img_path = _save_image(tmp_path / "art.jpg")
    _, (frames, speed) = _info_lines(output, _playing("movie", "Alien", year=1979), img_path)
    assert speed == 1000 and len(frames) == 12 + 4
    assert len({f.tobytes() for f in frames[12:]}) == 1


def test_gif_keeps_every_frame_equally_long_and_looking_the_same(tmp_path):
    from mediainfo.outputs.pixoo import _encode_gif

    output, _ = _gif_output(tmp_path, movie_layout="info")
    img_path = _save_image(tmp_path / "art.jpg")
    for title in ("Alien", "The Long and Winding Movie"):
        frames, speed = output._info_frames(_playing("movie", title, year=1979), img_path)
        gif = Image.open(io.BytesIO(_encode_gif(frames, speed)))
        assert gif.n_frames == len(frames)
        for index, frame in enumerate(frames):
            gif.seek(index)
            assert gif.info["duration"] == speed
            # Only the corner pixel may differ, by one step of blue.
            shown = gif.convert("RGB")
            corner, wanted = shown.getpixel((0, 0)), frame.getpixel((0, 0))
            assert corner[:2] == wanted[:2] and abs(corner[2] - wanted[2]) <= 1
            shown.putpixel((0, 0), wanted)
            assert shown.tobytes() == frame.tobytes()


def test_info_layout_limits_the_length_of_extreme_names(tmp_path):
    output, _ = _gif_output(tmp_path, movie_layout="info")
    img_path = _save_image(tmp_path / "art.jpg")
    frames, _ = output._info_frames(_playing("movie", "Long " * 60), img_path)
    assert len(frames) <= 240 + 600 + 60


def test_info_layout_wraps_long_names_without_server_host(tmp_path):
    output = PixooOutput(_config(music_layout="info"), _cache(tmp_path))
    img_path = _save_image(tmp_path / "art.jpg")
    song = _playing("music", "Go Your Own Way", "Fleetwood Mac", album="Rumours")
    lines, (frames, _) = _info_lines(output, song, img_path)
    assert lines == ["FLEETWOOD", "MAC", "GO YOUR", "OWN WAY", "RUMOURS"]
    assert len(frames) == 4
    song = _playing("music", "One Two Three Four Five Six " * 3, "Fleetwood Mac", album="Rumours")
    lines, _ = _info_lines(output, song, img_path)
    assert lines[:2] == ["FLEETWOOD", "MAC"] and lines[-1] == "RUMOURS" and len(lines) <= 6


def test_info_layout_shows_only_the_picture_without_drawable_text(tmp_path):
    output = PixooOutput(_config(movie_layout="info"), _cache(tmp_path))
    img_path = _save_image(tmp_path / "art.jpg")
    assert isinstance(output._info_frames(_playing("movie", "千と千尋"), img_path), Image.Image)


@pytest.mark.parametrize("settings", [{"size": 16}, {}])
def test_unusable_video_layouts_fall_back_to_full(tmp_path, settings):
    layout = "info" if settings else "x"
    output = PixooOutput(
        _config(movie_layout=layout, episode_layout=layout, **settings), _cache(tmp_path)
    )
    assert output._layouts["movie"] == output._layouts["episode"] == "full"


# ---------------------------------------------------------------------------
# keep_first_image
# ---------------------------------------------------------------------------


def _pictures(tmp_path):
    colors = {"a": (200, 0, 0), "b": (0, 0, 200)}
    return [_save_image(tmp_path / f"{n}.jpg", color=c) for n, c in colors.items()]


def test_pictures_rotate_unless_the_first_is_kept(tmp_path):
    first, second = _pictures(tmp_path)
    for keep in (False, True):
        output = PixooOutput(_config(keep_first_image=keep), _cache(tmp_path))
        movie = _playing("movie", "Alien", year=1979)
        assert len(_sent_frames(output, lambda: output.update(movie, _artwork(), first))) == 1
        frames = _sent_frames(output, lambda: output.update(movie, _artwork(), second))
        assert len(frames) == (0 if keep else 1)
        # Something else gets its own picture, and so does the same again after idle.
        other = _playing("movie", "Aliens", year=1986)
        frames = _sent_frames(output, lambda: output.update(other, _artwork(), second))
        assert frames == [output._led_image(second, 64).tobytes()]
        _sent_frames(output, output.on_idle)
        frames = _sent_frames(output, lambda: output.update(other, _artwork(), first))
        assert frames == [output._led_image(first, 64).tobytes()]


def test_kept_picture_gets_details_found_later(tmp_path):
    first, second = _pictures(tmp_path)
    output = PixooOutput(_config(keep_first_image=True, movie_layout="info"), _cache(tmp_path))
    before = _sent_frames(
        output, lambda: output.update(_playing("movie", "Alien"), _artwork(), first)
    )
    after = _sent_frames(
        output, lambda: output.update(_playing("movie", "Alien", year=1979), _artwork(), second)
    )
    assert after[0] == before[0] and after[-1] != before[-1]


def test_kept_picture_is_sent_again_after_a_failed_delivery(tmp_path):
    first, second = _pictures(tmp_path)
    output = PixooOutput(_config(keep_first_image=True), _cache(tmp_path))
    movie = _playing("movie", "Alien", year=1979)
    with patch.object(output, "_post", side_effect=OSError("offline")):
        with pytest.raises(OSError):
            output.update(movie, _artwork(), first)
    assert len(_sent_frames(output, lambda: output.update(movie, _artwork(), second))) == 1


def test_kept_picture_is_redrawn_when_the_display_mode_changes(tmp_path):
    first, second = _pictures(tmp_path)
    output = PixooOutput(_config(keep_first_image=True, movie_layout="info"), _cache(tmp_path))
    movie = _playing("movie", "Alien", year=1979)
    _sent_frames(output, lambda: output.update(movie, _artwork(), first))
    output.role = "cover"
    assert len(_sent_frames(output, lambda: output.update(movie, _artwork(), second))) == 1


# ---------------------------------------------------------------------------
# No flash between frames: channel and PicID handling
# ---------------------------------------------------------------------------


def _device(channel=3):
    """A fake Pixoo: records commands, answers Channel/GetIndex."""
    sent = []

    def post(payload):
        sent.append(payload)
        if payload["Command"] == "Channel/GetIndex":
            return {"error_code": 0, "SelectIndex": channel}
        return {"error_code": 0}

    return sent, post


def test_send_skips_channel_switch_when_already_on_custom(tmp_path):
    output = PixooOutput(_config(), _cache(tmp_path))
    sent, post = _device(channel=3)
    with patch.object(output, "_post", side_effect=post):
        output.on_idle()
    assert "Channel/SetIndex" not in [p["Command"] for p in sent]


def test_send_switches_back_when_device_left_the_channel(tmp_path):
    output = PixooOutput(_config(), _cache(tmp_path))
    sent, post = _device(channel=0)
    with patch.object(output, "_post", side_effect=post):
        output.on_idle()
    assert {"Command": "Channel/SetIndex", "SelectIndex": 3} in sent


def test_pic_id_resets_only_every_32_frames(tmp_path):
    from mediainfo.outputs.pixoo import _PIC_ID_LIMIT

    output = PixooOutput(_config(), _cache(tmp_path))
    sent, post = _device()
    with patch.object(output, "_post", side_effect=post):
        for _ in range(_PIC_ID_LIMIT + 1):
            output.on_idle()
    commands = [p["Command"] for p in sent]
    assert commands.count("Draw/ResetHttpGifId") == 2
    ids = [p["PicID"] for p in sent if p["Command"] == "Draw/SendHttpGif"]
    assert ids == list(range(1, _PIC_ID_LIMIT + 1)) + [1]


def test_16x16_frame_reenters_the_channel_before_every_frame(tmp_path):
    output = PixooOutput(_config(size=16), _cache(tmp_path))
    # Even when the device says it is on the right channel already: it can
    # be stuck on an old picture there.
    sent, post = _device(channel=3)
    with patch.object(output, "_post", side_effect=post):
        output.on_idle()
        output.on_idle()
    steps = [(p["Command"], p.get("SelectIndex", p.get("PicID"))) for p in sent]
    switch = [("Channel/SetIndex", 0), ("Channel/SetIndex", 3)]
    assert steps[:4] == [*switch, ("Draw/ResetHttpGifId", None), ("Draw/SendHttpGif", 1)]
    assert steps[-3:] == [*switch, ("Draw/SendHttpGif", 2)]


def test_pic_id_resets_after_a_failed_send(tmp_path):
    import requests

    output = PixooOutput(_config(), _cache(tmp_path))
    sent, post = _device()
    with patch.object(output, "_post", side_effect=post):
        output.on_idle()
        output.on_idle()
    with patch.object(output, "_post", side_effect=requests.ConnectionError("down")):
        with pytest.raises(requests.ConnectionError):
            output.on_idle()
    sent.clear()
    with patch.object(output, "_post", side_effect=post):
        output.on_idle()
    assert [p["Command"] for p in sent][1] == "Draw/ResetHttpGifId"


def test_post_returns_the_device_reply(tmp_path):
    output = PixooOutput(_config(), _cache(tmp_path))
    with patch("mediainfo.outputs.pixoo.requests.post") as mock_post:
        mock_post.return_value.json.return_value = {"SelectIndex": 3}
        assert output._post({"Command": "Channel/GetIndex"}) == {"SelectIndex": 3}
        mock_post.return_value.json.side_effect = ValueError("not json")
        assert output._post({"Command": "Draw/ResetHttpGifId"}) == {}


# ---------------------------------------------------------------------------
# clock_only
# ---------------------------------------------------------------------------


def test_clock_only_shows_the_clock_while_playing(tmp_path):
    img_path = _save_image(tmp_path / "art.jpg")
    output, clock, clock_frame, render = _alternating(tmp_path, clock_only=True)
    with render:
        assert _sent_frames(
            output, lambda: output.update(_now_playing(), _artwork(), img_path)
        ) == [clock_frame]
        assert output._clock_showing and output._art is None
        clock.now += 600  # no alternation back to artwork
        assert _sent_frames(output, output.on_schedule_tick) == []
        # Already showing this reading - stopping playback changes nothing.
        assert _sent_frames(output, output.on_idle) == []
        assert output._clock_showing


def test_clock_only_is_off_by_default(tmp_path):
    output = PixooOutput(_config(), _cache(tmp_path))
    assert not output._clock_only


def test_clock_only_is_ignored_on_the_16x16_frame(tmp_path):
    img_path = _save_image(tmp_path / "art.jpg")
    output = PixooOutput(_config(clock_only=True, size=16), _cache(tmp_path))
    frames = _sent_frames(output, lambda: output.update(_now_playing(), _artwork(), img_path))
    assert frames == [output._led_image(img_path, 16).tobytes()]


def test_alternation_only_for_ticked_media_types(tmp_path):
    from mediainfo.models import NowPlaying

    img_path = _save_image(tmp_path / "art.jpg")
    output, clock, clock_frame, render = _alternating(
        tmp_path, playing_clock_alternate_media_types=["music"]
    )
    movie = NowPlaying(source="kodi", media_type="movie", title="Matrix")
    with render:
        _sent_frames(output, lambda: output.update(movie, _artwork(), img_path))
        clock.now += 600
        assert _sent_frames(output, output.on_schedule_tick) == []
        assert not output._clock_showing
        # A song starts: it alternates.
        _sent_frames(output, lambda: output.update(_now_playing(), _artwork(), img_path))
        clock.now += 60
        assert _sent_frames(output, output.on_schedule_tick) == [clock_frame]
        # Back to a movie mid-clock: its artwork at once, and it stays.
        assert len(_sent_frames(output, lambda: output.update(movie, _artwork(), img_path))) == 1
        clock.now += 600
        assert _sent_frames(output, output.on_schedule_tick) == []


def test_alternation_defaults_to_every_media_type(tmp_path):
    output = PixooOutput(_config(), _cache(tmp_path))
    assert output._alternate_types == {"music", "movie", "episode"}


def test_alternation_with_no_ticked_media_types_shows_only_artwork(tmp_path):
    img_path = _save_image(tmp_path / "art.jpg")
    output, clock, clock_frame, render = _alternating(
        tmp_path, playing_clock_alternate_media_types=[]
    )
    with render:
        _sent_frames(output, lambda: output.update(_now_playing(), _artwork(), img_path))
        clock.now += 600
        assert _sent_frames(output, output.on_schedule_tick) == []


# ---------------------------------------------------------------------------
# Per-type display modes: {music,movie,episode}_display
# ---------------------------------------------------------------------------


def _episode():
    from mediainfo.models import NowPlaying

    return NowPlaying(source="kodi", media_type="episode", title="Serie", subtitle="S01E01")


def test_display_auto_follows_the_older_settings(tmp_path):
    output = PixooOutput(
        _config(playing_clock_alternate_seconds=60, playing_clock_alternate_media_types=["music"]),
        _cache(tmp_path),
    )
    assert output._display_modes == {
        "music": "alternate",
        "movie": "artwork",
        "episode": "artwork",
    }
    assert PixooOutput(_config(), _cache(tmp_path))._display_modes == {
        "music": "artwork",
        "movie": "artwork",
        "episode": "artwork",
    }


def test_display_clock_shows_only_the_word_clock_for_that_type(tmp_path):
    img_path = _save_image(tmp_path / "art.jpg")
    output, clock, clock_frame, render = _alternating(tmp_path, seconds=0, episode_display="clock")
    with render:
        assert _sent_frames(output, lambda: output.update(_episode(), _artwork(), img_path)) == [
            clock_frame
        ]
        clock.now += 600
        assert _sent_frames(output, output.on_schedule_tick) == []
        assert output._clock_showing
        # Music (auto, alternation off) shows its artwork.
        song = _sent_frames(output, lambda: output.update(_now_playing(), _artwork(), img_path))
        assert len(song) == 1 and song[0] != clock_frame


def test_display_alternate_works_with_alternate_seconds_zero(tmp_path):
    img_path = _save_image(tmp_path / "art.jpg")
    output, clock, clock_frame, render = _alternating(
        tmp_path, seconds=0, episode_display="alternate"
    )
    with render:
        _sent_frames(output, lambda: output.update(_episode(), _artwork(), img_path))
        clock.now += 59
        assert _sent_frames(output, output.on_schedule_tick) == []
        clock.now += 1
        assert _sent_frames(output, output.on_schedule_tick) == [clock_frame]


def test_display_artwork_overrides_auto_alternation(tmp_path):
    img_path = _save_image(tmp_path / "art.jpg")
    output, clock, clock_frame, render = _alternating(tmp_path, music_display="artwork")
    with render:
        _sent_frames(output, lambda: output.update(_now_playing(), _artwork(), img_path))
        clock.now += 600
        assert _sent_frames(output, output.on_schedule_tick) == []


def test_display_clock_modes_fall_back_to_artwork_on_the_16x16_frame(tmp_path):
    output = PixooOutput(
        _config(size=16, music_display="clock", movie_display="alternate"), _cache(tmp_path)
    )
    assert output._display_modes["music"] == "artwork"
    assert output._display_modes["movie"] == "artwork"


def test_display_unknown_mode_falls_back_to_auto(tmp_path):
    output = PixooOutput(_config(movie_display="x"), _cache(tmp_path))
    assert output._display_modes["movie"] == "artwork"


# ---------------------------------------------------------------------------
# Word clock letter case
# ---------------------------------------------------------------------------


def test_clock_case_defaults_to_capitals_and_is_passed_to_the_renderer(tmp_path):
    from mediainfo.imaging import word_clock

    reading = word_clock.spoken_lines(10, 20)
    for kwargs, expected in (
        ({}, ("upper", "upper")),
        (
            {"idle_clock_header_case": "sentence", "idle_clock_time_case": "upper"},
            ("sentence", "upper"),
        ),
        ({"idle_clock_time_case": "sentence"}, ("upper", "sentence")),
    ):
        output = PixooOutput(_config(idle_clock=True, **kwargs), _cache(tmp_path))
        with patch.object(
            word_clock, "render_now", return_value=(reading, word_clock.render(reading))
        ) as render_now:
            _sent_frames(output, output.on_idle)
        call = render_now.call_args.kwargs
        assert (call["header_case"], call["time_case"]) == expected


def test_unknown_clock_case_falls_back_to_capitals(tmp_path):
    output = PixooOutput(_config(idle_clock_time_case="x"), _cache(tmp_path))
    assert output._time_case == "upper"


def test_music_text_case_defaults_to_capitals(tmp_path):
    from mediainfo.imaging import word_clock

    img_path = _save_image(tmp_path / "art.jpg")
    output = PixooOutput(_config(music_layout="split"), _cache(tmp_path))
    with patch.object(word_clock, "render_blocks", wraps=word_clock.render_blocks) as render_blocks:
        output._split_music_frame(_music("Ett litet ord", "Kent"), img_path, _NOON)
    assert render_blocks.call_args.args[0][0][0][0] == ("KENT", True)


def test_music_text_case_written_keeps_the_names_capitals(tmp_path):
    from mediainfo.imaging import word_clock

    img_path = _save_image(tmp_path / "art.jpg")
    output = PixooOutput(_config(music_layout="split", music_text_case="written"), _cache(tmp_path))
    with patch.object(word_clock, "render_blocks", wraps=word_clock.render_blocks) as render_blocks:
        output._split_music_frame(_music("Ett litet ord", "ABBA"), img_path, _NOON)
    assert render_blocks.call_args.args[0][0][0] == [
        ("ABBA", True),
        ("Ett litet", False),
        ("ord", False),
    ]
    _, texts = output._split_music_frame(
        _music("Here Comes the Sun (Live)", "Electric Light Orchestra"), img_path, _NOON
    )
    assert [t for t, *_ in texts] == ["Electric Light Orchestra", "Here Comes the Sun (Live)"]


def test_unknown_music_text_case_falls_back_to_capitals(tmp_path):
    output = PixooOutput(_config(music_text_case="x"), _cache(tmp_path))
    assert output._music_text_case == "upper"


def test_music_text_font_pixoo_always_uses_the_pixoo_text(tmp_path):
    from mediainfo.imaging import word_clock

    img_path = _save_image(tmp_path / "art.jpg")
    output = PixooOutput(
        _config(music_layout="split", music_text_font="pixoo", music_text_case="written"),
        _cache(tmp_path),
    )
    image, texts = output._split_music_frame(_music("Vinterland", "Kent"), img_path, _NOON)
    dim, main = word_clock.theme_colors("plain")
    assert texts == [("Kent", 2, dim), ("Vinterland", 16, main)]
    assert image.crop((0, 0, 64, 32)).getbbox() is None


def test_music_text_font_defaults_to_the_clock_font(tmp_path):
    img_path = _save_image(tmp_path / "art.jpg")
    output = PixooOutput(_config(music_layout="split"), _cache(tmp_path))
    _, texts = output._split_music_frame(_music("Vinterland", "Kent"), img_path, _NOON)
    assert texts == []
    assert PixooOutput(_config(music_text_font="x"), _cache(tmp_path))._music_text_font == "clock"

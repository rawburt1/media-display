"""Tests for the ESP32 display output (pre-sized baseline JPEG for ESPHome)."""

import datetime
import io
from pathlib import Path

import pydantic
import pytest
from flask import Flask
from PIL import Image

from mediainfo.config import EspDisplayConfig
from mediainfo.models import Artwork, NowPlaying
from mediainfo.outputs import esp_display
from mediainfo.outputs.esp_display import EspDisplayOutput, render_for_panel

_MUSIC = NowPlaying(
    source="sonos", media_type="music", title="Song", subtitle="Artist", album="Album"
)
_IDLE = NowPlaying(source="idle", media_type="wallpaper", title="Wallpaper")
_ART = Artwork(url="https://example.com/cover.jpg", label="Cover")


def _img(tmp_path: Path, name="cover.jpg", size=(1000, 1000), color=(200, 30, 30), **save):
    p = tmp_path / name
    Image.new("RGB", size, color).save(p, **save)
    return p


def _output(**kwargs):
    return EspDisplayOutput(EspDisplayConfig(enabled=True, **kwargs))


def _client(output, url_prefix="/esp_display"):
    # Named after a mediainfo.outputs module so templates/ resolves the
    # same way it does on the real SharedHttpServer.
    app = Flask("mediainfo.outputs.esp_display")
    app.register_blueprint(output.build_http_blueprint(url_prefix), url_prefix=url_prefix)
    return app.test_client()


def _is_progressive(jpeg: bytes) -> bool:
    with Image.open(io.BytesIO(jpeg)) as im:
        return bool(im.info.get("progressive") or im.info.get("progression"))


def test_disabled_by_default():
    assert EspDisplayConfig().enabled is False


def test_config_rejects_bad_values():
    with pytest.raises(pydantic.ValidationError):
        EspDisplayConfig(jpeg_quality=0)
    with pytest.raises(pydantic.ValidationError):
        EspDisplayConfig(width=5)
    with pytest.raises(pydantic.ValidationError):
        EspDisplayConfig(unknown_key=1)


def test_render_progressive_source_becomes_baseline_at_panel_size(tmp_path):
    src = _img(tmp_path, size=(1500, 1500), format="JPEG", progressive=True)
    jpeg = render_for_panel(src, 480, 480, "contain", 85)
    with Image.open(io.BytesIO(jpeg)) as im:
        assert im.format == "JPEG"
        assert im.size == (480, 480)
        assert im.mode == "RGB"
    assert not _is_progressive(jpeg)


def test_render_contain_letterboxes_non_square(tmp_path):
    src = _img(tmp_path, name="poster.png", size=(400, 800), color=(255, 255, 255))
    jpeg = render_for_panel(src, 480, 480, "contain", 90)
    with Image.open(io.BytesIO(jpeg)) as im:
        assert im.size == (480, 480)
        left = im.getpixel((5, 240))
        middle = im.getpixel((240, 240))
    assert max(left) < 30  # black bar
    assert min(middle) > 220  # image content


def test_render_cover_fills_panel(tmp_path):
    src = _img(tmp_path, name="poster.png", size=(400, 800), color=(255, 255, 255))
    jpeg = render_for_panel(src, 480, 480, "cover", 90)
    with Image.open(io.BytesIO(jpeg)) as im:
        assert min(im.getpixel((5, 240))) > 220


def test_render_converts_rgba(tmp_path):
    p = tmp_path / "a.png"
    Image.new("RGBA", (300, 300), (0, 0, 255, 128)).save(p)
    jpeg = render_for_panel(p, 120, 100, "contain", 80)
    with Image.open(io.BytesIO(jpeg)) as im:
        assert im.size == (120, 100)


def test_state_idle_before_anything_plays():
    client = _client(_output())
    resp = client.get("/esp_display/state")
    assert resp.status_code == 200
    assert resp.get_data(as_text=True) == "idle"
    assert resp.headers["Cache-Control"] == "no-store"
    assert client.get("/esp_display/image.jpg").status_code == 404


def test_update_serves_image_and_version(tmp_path):
    output = _output()
    client = _client(output)
    output.update(_MUSIC, _ART, _img(tmp_path))

    version = client.get("/esp_display/state").get_data(as_text=True)
    assert version != "idle" and len(version) == 12

    resp = client.get("/esp_display/image.jpg")
    assert resp.status_code == 200
    assert resp.mimetype == "image/jpeg"
    assert resp.headers["ETag"] == f'"{version}"'
    with Image.open(io.BytesIO(resp.data)) as im:
        assert im.size == (480, 480)

    data = client.get("/esp_display/api/state").get_json()
    assert data == {
        "state": "playing",
        "version": version,
        "title": "Song",
        "artist": "Artist",
        "album": "Album",
        "source": "sonos",
        "media_type": "music",
    }


def test_image_survives_source_file_deletion(tmp_path):
    # The orchestrator deletes image_path right after update() returns.
    output = _output()
    path = _img(tmp_path)
    output.update(_MUSIC, _ART, path)
    path.unlink()
    assert _client(output).get("/esp_display/image.jpg").status_code == 200


def test_version_changes_with_image_and_is_stable_for_same_image(tmp_path):
    output = _output()
    client = _client(output)
    output.update(_MUSIC, _ART, _img(tmp_path, "a.png", color=(255, 0, 0)))
    v1 = client.get("/esp_display/state").get_data(as_text=True)
    output.update(_MUSIC, _ART, _img(tmp_path, "b.png", color=(255, 0, 0)))
    assert client.get("/esp_display/state").get_data(as_text=True) == v1
    output.update(_MUSIC, _ART, _img(tmp_path, "c.png", color=(0, 0, 255)))
    assert client.get("/esp_display/state").get_data(as_text=True) != v1


def test_on_idle_clears(tmp_path):
    output = _output()
    client = _client(output)
    output.update(_MUSIC, _ART, _img(tmp_path))
    output.on_idle()
    assert client.get("/esp_display/state").get_data(as_text=True) == "idle"
    assert client.get("/esp_display/image.jpg").status_code == 404
    assert client.get("/esp_display/api/state").get_json()["state"] == "idle"


def test_idle_wallpaper_treated_as_idle_by_default(tmp_path):
    output = _output()
    client = _client(output)
    output.update(_MUSIC, _ART, _img(tmp_path))
    output.update(_IDLE, _ART, _img(tmp_path, "wall.png"))
    assert client.get("/esp_display/state").get_data(as_text=True) == "idle"


def test_idle_wallpaper_shown_when_enabled(tmp_path):
    output = _output(show_idle_images=True)
    client = _client(output)
    output.update(_IDLE, _ART, _img(tmp_path, "wall.png"))
    assert client.get("/esp_display/state").get_data(as_text=True) != "idle"
    assert client.get("/esp_display/image.jpg").status_code == 200


def test_custom_size(tmp_path):
    output = _output(width=320, height=240, fit="cover")
    output.update(_MUSIC, _ART, _img(tmp_path))
    resp = _client(output).get("/esp_display/image.jpg")
    with Image.open(io.BytesIO(resp.data)) as im:
        assert im.size == (320, 240)


def test_index_page_lists_device_urls(tmp_path):
    output = _output()
    client = _client(output)
    page = client.get("/esp_display/").get_data(as_text=True)
    assert "/esp_display/state" in page
    assert "/esp_display/image.jpg" in page
    output.update(_MUSIC, _ART, _img(tmp_path))
    page = client.get("/esp_display/").get_data(as_text=True)
    assert "Song" in page and "/esp_display/image.jpg?v=" in page


def test_only_album_art_for_music():
    assert EspDisplayOutput.music_album_art_only is True


def test_keep_first_image_is_off_by_default(tmp_path):
    output = _output()
    output.update(_MUSIC, _ART, _img(tmp_path, "a.jpg", color=(200, 0, 0)))
    first = output.snapshot()[0]
    output.update(_MUSIC, _ART, _img(tmp_path, "b.jpg", color=(0, 0, 200)))
    assert output.snapshot()[0] != first


def test_keep_first_image_keeps_the_tracks_first_cover(tmp_path):
    output = _output(keep_first_image=True)
    output.update(_MUSIC, _ART, _img(tmp_path, "a.jpg", color=(200, 0, 0)))
    first = output.snapshot()[0]
    # A looked-up cover, then a rotation, for the same track: ignored.
    output.update(_MUSIC, _ART, _img(tmp_path, "b.jpg", color=(0, 0, 200)))
    output.update(_MUSIC, _ART, _img(tmp_path, "c.jpg", color=(0, 200, 0)))
    assert output.snapshot()[0] == first

    # A new track gets its own first cover.
    next_track = NowPlaying(source="sonos", media_type="music", title="Next", subtitle="Artist")
    output.update(next_track, _ART, _img(tmp_path, "b.jpg", color=(0, 0, 200)))
    second = output.snapshot()[0]
    assert second != first

    # After idle, the same track starting again shows its cover again.
    output.on_idle()
    output.update(next_track, _ART, _img(tmp_path, "c.jpg", color=(0, 200, 0)))
    assert output.snapshot()[0] not in ("idle", second)


def _at(monkeypatch, hour, minute):
    now = datetime.datetime(2026, 1, 1, hour, minute)
    monkeypatch.setattr(esp_display, "_now", lambda: now)


def test_idle_clock_is_off_by_default():
    assert EspDisplayConfig().idle_clock is False


def test_idle_clock_shows_while_nothing_plays(monkeypatch):
    _at(monkeypatch, 14, 25)
    client = _client(_output(idle_clock=True))
    version = client.get("/esp_display/state").get_data(as_text=True)
    assert version != "idle"
    resp = client.get("/esp_display/image.jpg")
    assert resp.status_code == 200
    assert not _is_progressive(resp.data)
    with Image.open(io.BytesIO(resp.data)) as im:
        assert im.size == (480, 480)
        assert im.convert("L").getextrema()[1] > 150
    data = client.get("/esp_display/api/state").get_json()
    assert (data["state"], data["title"], data["version"]) == ("clock", "", version)
    assert "word clock" in client.get("/esp_display/").get_data(as_text=True)


def test_idle_clock_changes_with_the_minute_only(monkeypatch):
    output = _output(idle_clock=True)
    _at(monkeypatch, 9, 25)
    first = output.snapshot()
    with monkeypatch.context() as m:
        # Nothing new to read: not drawn again.
        m.setattr(esp_display, "render_clock", None)
        assert output.snapshot() == first
    _at(monkeypatch, 9, 26)
    assert output.snapshot()[0] != first[0]


def test_artwork_replaces_the_clock_and_idle_brings_it_back(tmp_path, monkeypatch):
    _at(monkeypatch, 9, 25)
    output = _output(idle_clock=True)
    clock = output.snapshot()[0]
    output.update(_MUSIC, _ART, _img(tmp_path))
    assert output.snapshot()[0] != clock
    assert _client(output).get("/esp_display/api/state").get_json()["state"] == "playing"
    output.on_idle()
    assert output.snapshot()[0] == clock


def test_idle_clock_goes_before_wallpapers(tmp_path, monkeypatch):
    _at(monkeypatch, 9, 25)
    output = _output(idle_clock=True, show_idle_images=True)
    clock = output.snapshot()[0]
    output.update(_IDLE, _ART, _img(tmp_path, "wall.png"))
    assert output.snapshot()[0] == clock


def test_idle_clock_is_dark_outside_active_hours(monkeypatch):
    output = _output(idle_clock=True, active_hours="06:00-23:00")
    client = _client(output)
    outside = []
    monkeypatch.setattr(esp_display, "outside_active_hours", lambda config: bool(outside))
    assert client.get("/esp_display/state").get_data(as_text=True) != "idle"
    outside.append(True)
    assert client.get("/esp_display/state").get_data(as_text=True) == "idle"
    assert client.get("/esp_display/image.jpg").status_code == 404


def test_idle_clock_settings_change_the_picture(monkeypatch):
    _at(monkeypatch, 15, 40)
    looks = [
        {},
        {"idle_clock_theme": "neon"},
        {"idle_clock_12h": True},
        {"idle_clock_12h": True, "idle_clock_phrase": "halv"},
        {"idle_clock_header_case": "sentence"},
        {"idle_clock_time_case": "sentence"},
    ]
    versions = {_output(idle_clock=True, **look).snapshot()[0] for look in looks}
    assert len(versions) == len(looks)


def test_unknown_clock_settings_fall_back(monkeypatch, caplog):
    _at(monkeypatch, 15, 40)
    output = _output(idle_clock=True, idle_clock_theme="disco", idle_clock_phrase="x")
    assert output.snapshot()[0] == _output(idle_clock=True).snapshot()[0]
    assert "idle_clock_theme" in caplog.text and "idle_clock_phrase" in caplog.text


@pytest.mark.parametrize("size", [(16, 16), (100, 60), (320, 240), (480, 480), (800, 480)])
def test_idle_clock_fits_any_panel(size, monkeypatch):
    _at(monkeypatch, 23, 57)
    jpeg = _output(idle_clock=True, width=size[0], height=size[1]).snapshot()[1]
    with Image.open(io.BytesIO(jpeg)) as im:
        assert im.size == size

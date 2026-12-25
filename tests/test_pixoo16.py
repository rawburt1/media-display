"""Profile selection, preview and device delivery must agree down to the pixel."""

import base64
import dataclasses
import datetime
import io
import json
import threading
from pathlib import Path
from unittest.mock import patch

import pytest
from flask import Flask
from PIL import Image, ImageDraw

from mediainfo.cache import ImageCache
from mediainfo.config import Config, ConfigUiConfig, Pixoo16Config, PixooConfig
from mediainfo.configui.config_schema import _build_schema
from mediainfo.configui.config_store import ConfigStore
from mediainfo.configui.output import ConfigUiOutput
from mediainfo.imaging.led_render import LedSettings, render_led
from mediainfo.imaging.pixoo16 import PROFILES, _remove_specks, compare, subject_crop
from mediainfo.models import Artwork, NowPlaying
from mediainfo.outputs.pixoo import Pixoo16Output, PixooOutput


def cover():
    image = Image.new("RGB", (240, 96), "navy")
    ImageDraw.Draw(image).ellipse((182, 20, 226, 76), fill="orange", outline="white", width=4)
    return image


def test_crop_follows_off_center_subject():
    crop = subject_crop(cover())
    assert crop.width == crop.height < 96
    assert crop.getpixel((crop.width // 2, crop.height // 2)) == (255, 165, 0)
    assert compare(cover(), crop_strategy="center").crop.getcolors() == [(96**2, (0, 0, 128))]
    assert subject_crop(Image.new("RGB", (23, 50))).size == (23, 23)


def test_native_pixel_art_survives_auto():
    image = Image.linear_gradient("L").resize((16, 16)).convert("RGB")
    result = compare(image, palette_size=4)
    assert result.frames[result.best].tobytes() == image.tobytes()


def test_scores_and_palette():
    result = compare(cover(), palette_size=8)
    assert set(result.frames) == set(PROFILES) == set(result.scores)
    assert len({f.tobytes() for f in result.frames.values()}) == len(PROFILES)
    for frame in result.frames.values():
        assert frame.size == (16, 16) and frame.mode == "RGB"
        assert len(frame.getcolors()) <= 8
    assert len(result.frames["game_boy"].getcolors()) <= 4
    assert result.scores[result.best] == max(result.scores.values())
    assert result.scores == compare(cover(), palette_size=8).scores


def test_icon_is_bold_and_free_of_specks():
    image = Image.effect_noise((160, 160), 20).convert("RGB")  # a grainy mid-grey photo
    ImageDraw.Draw(image).rectangle((40, 40, 119, 119), fill=(200, 60, 40))
    icon = compare(image, crop_strategy="center", palette_size=24).frames["icon"]
    assert len(icon.getcolors()) <= 8
    # The square stays one solid block with sharp edges.
    square = icon.crop((4, 4, 12, 12)).getcolors()
    assert len(square) == 1
    r, g, b = square[0][1]
    assert r > 180 and r > 2 * max(g, b)
    assert icon.getpixel((3, 8)) != square[0][1] != icon.getpixel((12, 8))


def test_specks_go_but_contrasting_details_stay():
    image = Image.new("RGB", (16, 16), (100, 100, 100))
    image.putpixel((4, 4), (130, 100, 100))
    image.putpixel((10, 10), (255, 255, 255))
    cleaned = _remove_specks(image)
    assert cleaned.getpixel((4, 4)) == (100, 100, 100)
    assert cleaned.getpixel((10, 10)) == (255, 255, 255)


def test_wrong_frame_size_is_never_sent(tmp_path):
    output = PixooOutput(PixooConfig(ip="device", size=16), ImageCache(tmp_path))
    with patch.object(output, "_post", return_value={}) as post, pytest.raises(ValueError):
        output._send_image(Image.new("RGB", (64, 64)))
    post.assert_not_called()


def test_cache_partition(tmp_path):
    def key(mode, size):
        return PixooOutput(
            PixooConfig(size=size, pixoo16_profile=mode), ImageCache(tmp_path)
        )._led_cache_key()

    assert key("auto", 16) != key("neon", 16)
    assert key("auto", 64) == key("neon", 64)
    with pytest.raises(ValueError):
        key("unknown", 16)


@pytest.fixture
def studio(tmp_path):
    ui = ConfigUiOutput(ConfigUiConfig(enabled=True), Path("config.example.yaml"))
    cache = ui._cache = ImageCache(tmp_path / "cache")
    app = Flask("mediainfo.outputs.config_ui", static_folder=None)
    app.register_blueprint(ui.build_http_blueprint("/config"), url_prefix="/config")
    path = tmp_path / "cover.png"
    cover().save(path)

    def preview(mode, action="preview", path=path, **settings):
        return app.test_client().post(
            "/config/api/preview/pixoo",
            data={
                "file": (io.BytesIO(path.read_bytes()), "cover.png"),
                "settings": json.dumps(
                    {"size": 16, "ip": "device", "pixoo16_profile": mode, **settings}
                ),
                "action": action,
            },
            headers={"X-Requested-With": "XMLHttpRequest"},
        )

    return cache, path, preview


@pytest.mark.parametrize("mode", ["auto", *PROFILES])
def test_preview_matches_wifi_payload(studio, mode):
    cache, path, preview = studio
    data = preview(mode).get_json()
    assert data["final"] == data["profiles"][data["best"] if mode == "auto" else mode]
    pixels = Image.open(io.BytesIO(base64.b64decode(data["final"]))).tobytes()
    output = Pixoo16Output(Pixoo16Config(ip="device", pixoo16_profile=mode), cache)
    with patch.object(output, "_post", return_value={}) as post:
        output.update(
            NowPlaying(source="kodi", media_type="music", title="Test"),
            Artwork(url="file://cover.png"),
            path,
        )
    gif = next(c.args[0] for c in post.call_args_list if c.args[0]["Command"] == "Draw/SendHttpGif")
    assert gif["PicWidth"] == 16 and base64.b64decode(gif["PicData"]) == pixels


def _sent_pixels(output, path):
    with patch.object(output, "_post", return_value={}) as post:
        output.update(
            NowPlaying(source="kodi", media_type="music", title="Test"),
            Artwork(url="file://cover.png"),
            path,
        )
    (gif,) = [c.args[0] for c in post.call_args_list if c.args[0]["Command"] == "Draw/SendHttpGif"]
    return gif["PicWidth"], base64.b64decode(gif["PicData"])


@pytest.mark.parametrize("transparent", [False, True])
@pytest.mark.parametrize(
    "size, mode", [(16, "legacy"), (16, "auto"), (16, "icon"), (64, "legacy"), (64, "neon")]
)
def test_preview_and_device_agree(studio, tmp_path, size, mode, transparent):
    cache, path, preview = studio
    if transparent:
        # Hidden colour under the transparent part must not show anywhere.
        image = Image.new("RGBA", (200, 200), (255, 0, 0, 0))
        ImageDraw.Draw(image).rectangle((60, 60, 140, 140), fill=(0, 90, 200, 255))
        path = tmp_path / "logo.png"
        image.save(path)
    settings = dict(palette_size=6, dithering="ordered", contrast_boost="high")
    data = preview(mode, path=path, size=size, **settings).get_json()
    if size == 16:
        output = Pixoo16Output(Pixoo16Config(ip="device", pixoo16_profile=mode, **settings), cache)
    else:
        # A profile left over from an old config does nothing on the big one.
        output = PixooOutput(PixooConfig(ip="device", pixoo16_profile=mode, **settings), cache)
    final = Image.open(io.BytesIO(base64.b64decode(data["final"]))).convert("RGB")
    assert final.size == (size, size)
    assert _sent_pixels(output, path) == (size, final.tobytes())


# A changed value for every setting, so that a new one can't be forgotten.
_CHANGED = {
    "crop_strategy": "center",
    "palette_size": 7,
    "dithering": "ordered",
    "contrast_boost": "high",
    "saturation_boost": "off",
    "dark_image_boost": False,
    "pixel_art_mode": False,
    "text_detection_enabled": True,
    "text_detection_model_path": "/models/east.pb",
    "remove_small_text": False,
    "preserve_large_logos": False,
    "text_removal_method": "crop_preference",
    "max_logo_area_percent": 12.5,
    "pixoo16_profile": "neon",
}


def test_led_settings_have_the_config_defaults():
    assert set(_CHANGED) == {f.name for f in dataclasses.fields(LedSettings)}
    assert LedSettings.from_config(PixooConfig()) == LedSettings()
    assert LedSettings.from_config(Pixoo16Config()) == LedSettings()


@pytest.mark.parametrize("name", _CHANGED)
def test_every_setting_reaches_device_preview_and_cache_key(studio, name):
    cache, path, preview = studio
    changed = {name: _CHANGED[name]}
    default = Pixoo16Output(Pixoo16Config(ip="device"), cache)
    output = Pixoo16Output(Pixoo16Config(ip="device", **changed), cache)
    assert output._led_cache_key() != default._led_cache_key()

    used = []

    def spy(image, size, settings, **kwargs):
        used.append((size, settings))
        return render_led(image, size, LedSettings(), **kwargs)

    with (
        patch("mediainfo.outputs.pixoo.render_led", spy),
        patch("mediainfo.configui.output.render_led", spy),
    ):
        output._build_led_image(cover())
        assert preview("legacy", **changed).status_code == 200
    assert used == [(16, dataclasses.replace(LedSettings(), **changed))] * 2


def test_cache_keys_are_unchanged(tmp_path):
    """Or every saved picture would be drawn again after an upgrade."""
    cache = ImageCache(tmp_path)
    small = Pixoo16Output(Pixoo16Config(pixoo16_profile="auto"), cache)
    assert small._led_cache_key() == "86be1ee95d221765"
    big = PixooOutput(PixooConfig(), cache)
    assert big._led_cache_key() == "cbaf239964a451bb"
    assert big._led_cache_key(48) == "6da0aadedcaaebe7"


@pytest.mark.parametrize(
    "bad", [{"palette_size": 1}, {"palette_size": None}, {"dithering": []}, {"size": 0}]
)
def test_preview_rejects_bad_settings(studio, bad):
    response = studio[2]("legacy", **bad)
    assert response.status_code == 400
    assert response.get_json()["error"] == "Invalid display settings"


def test_digit_clock_replaces_the_picture_when_idle(studio):
    cache, path, _ = studio
    output = Pixoo16Output(Pixoo16Config(ip="device", idle_clock=True), cache)
    output._now = lambda: datetime.datetime(2026, 1, 1, 12, 34)
    _, picture = _sent_pixels(output, path)
    with patch.object(output, "_post", return_value={}) as post:
        output.on_idle()
    (gif,) = [c.args[0] for c in post.call_args_list if c.args[0]["Command"] == "Draw/SendHttpGif"]
    pixels = base64.b64decode(gif["PicData"])
    assert gif["PicWidth"] == 16 and len(pixels) == 16 * 16 * 3
    assert any(pixels) and pixels != picture


def test_pin_and_reset_override_cached_render(studio):
    cache, path, preview = studio

    def pixels(ip):
        return PixooOutput(PixooConfig(ip=ip, size=16), cache)._led_image(path, 16).tobytes()

    before = pixels("device")
    assert preview("neon", "pin").get_json()["pinned"]
    pinned = pixels("device")
    assert pinned != before == pixels("other")
    jpeg = path.with_suffix(".jpg")
    jpeg.write_bytes(ImageCache._as_jpeg(path.read_bytes()))
    assert (
        PixooOutput(PixooConfig(ip="device", size=16), cache)._led_image(jpeg, 16).tobytes()
        == pinned
    )
    assert not preview("auto", "reset").get_json()["pinned"]
    assert pixels("device") == before
    assert preview("bad").status_code == 400


def test_pixoo16_output_matches_the_old_size_16_entry(tmp_path):
    settings = dict(ip="device", label="Desk", palette_size=8, allow_sources=["kodi"])
    old = PixooOutput(PixooConfig(size=16, **settings), ImageCache(tmp_path))
    new = Pixoo16Output(Pixoo16Config(**settings), ImageCache(tmp_path))
    assert new.name == "pixoo16"
    assert new.config == old.config
    assert new._led_cache_key() == old._led_cache_key()
    assert not new.serves_http


def test_form_shows_only_settings_that_apply():
    outputs = _build_schema()["outputs"]
    big, small = ({f["name"]: f for f in outputs[t]} for t in ("pixoo", "pixoo16"))
    assert not {"size", "pixoo16_profile"} & set(big)
    assert not {"size", "music_layout", "clock_only", "server_host"} & set(small)
    assert "digits" in small["idle_clock"]["help"]
    assert small["pixoo16_profile"]["essential"] and small["palette_size"]["help"]


def test_saving_moves_an_old_entry_in_config_yaml(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text(
        """\
config_version: 3
outputs:
  pixoo:
  # The big one
  - enabled: true
    ip: 10.0.0.1
    size: 64
  - enabled: true
    # The small one
    ip: 10.0.0.2
    size: 16
    music_layout: full
    transforms: [grayscale]
  web:
    enabled: true  # keep
"""
    )
    store = ConfigStore(path, threading.Lock())
    shown, _ = store.get_output_instances()
    assert [i["ip"] for i in shown["pixoo"]] == ["10.0.0.1"]
    assert [i["ip"] for i in shown["pixoo16"]] == ["10.0.0.2"]

    # Saving something else leaves the file's Pixoo entries as they are.
    assert store.save_form({"general.poll_interval_seconds": 7}, {})[0] is None
    assert "size: 16" in path.read_text()

    shown["pixoo16"][0]["palette_size"] = 8
    assert store.save_form({}, {"pixoo16": shown["pixoo16"]})[0] is None
    text = path.read_text()
    assert "size: 16" not in text and "# The big one" in text and "# keep" in text
    outputs = Config.load(path).outputs
    assert [c.ip for c in outputs["pixoo"]] == ["10.0.0.1"]
    (small,) = outputs["pixoo16"]
    assert (small.ip, small.palette_size, small.transforms) == ("10.0.0.2", 8, ["grayscale"])

"""Profile selection, preview and device delivery must agree down to the pixel."""

import base64
import io
import json
from pathlib import Path
from unittest.mock import patch

import pytest
from flask import Flask
from PIL import Image, ImageDraw

from mediainfo.cache import ImageCache
from mediainfo.config import ConfigUiConfig, PixooConfig
from mediainfo.configui.output import ConfigUiOutput
from mediainfo.imaging.pixoo16 import PROFILES, compare, subject_crop
from mediainfo.models import Artwork, NowPlaying
from mediainfo.outputs.pixoo import PixooOutput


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
    assert len({f.tobytes() for f in result.frames.values()}) == 8
    for frame in result.frames.values():
        assert frame.size == (16, 16) and frame.mode == "RGB"
        assert len(frame.getcolors()) <= 8
    assert len(result.frames["game_boy"].getcolors()) <= 4
    assert result.scores[result.best] == max(result.scores.values())
    assert result.scores == compare(cover(), palette_size=8).scores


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

    def preview(mode, action="preview"):
        return app.test_client().post(
            "/config/api/preview/pixoo",
            data={
                "file": (io.BytesIO(path.read_bytes()), "cover.png"),
                "settings": json.dumps({"size": 16, "ip": "device", "pixoo16_profile": mode}),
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
    output = PixooOutput(PixooConfig(ip="device", size=16, pixoo16_profile=mode), cache)
    with patch.object(output, "_post", return_value={}) as post:
        output.update(
            NowPlaying(source="kodi", media_type="music", title="Test"),
            Artwork(url="file://cover.png"),
            path,
        )
    gif = next(c.args[0] for c in post.call_args_list if c.args[0]["Command"] == "Draw/SendHttpGif")
    assert gif["PicWidth"] == 16 and base64.b64decode(gif["PicData"]) == pixels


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

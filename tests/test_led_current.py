"""The config UI's LED comparison of the picture a Pixoo has right now."""

import base64
import io
import json
import threading
from pathlib import Path
from unittest.mock import patch

import pytest
from flask import Flask
from PIL import Image

from mediainfo.cache import ImageCache
from mediainfo.config import ConfigUiConfig, Pixoo16Config, PixooConfig
from mediainfo.configui.output import ConfigUiOutput
from mediainfo.imaging.pixoo16 import pin_path
from mediainfo.led_screens import LedScreens, PictureHolder, ShownPicture, find_led_screens
from mediainfo.models import Artwork
from mediainfo.outputs.pixoo import Pixoo16Output, PixooOutput
from mediainfo.registries import instance_keys
from tests.test_hitster_safe import Source, run  # noqa: F401
from tests.test_pixoo16 import cover
from tests.test_playback_workers import eventually

HEADERS = {"X-Requested-With": "XMLHttpRequest"}
SMALL, BIG = {"type": "pixoo16", "instance_index": 0}, {"type": "pixoo", "instance_index": 0}


@pytest.fixture
def art(tmp_path):
    def make(name, image=None):
        path = tmp_path / f"{name}.png"
        (image or cover().resize((480, 480))).save(path)
        return Artwork(url=path.as_uri(), label=name)

    return make


@pytest.fixture
def lab(tmp_path, run):  # noqa: F811
    """Start real Pixoo outputs with their device calls replaced, plus the
    config UI looking at them."""

    class Lab:
        def start(self, sources, outputs):
            self.outputs = outputs
            for output in outputs:
                output.sent = []
                output._post = lambda payload, sent=output.sent: sent.append(payload) or {}
                output.gate = threading.Event()  # the run fixture opens it
            self.orch = run(sources, outputs)
            self.screens = LedScreens(
                find_led_screens(outputs, instance_keys(outputs)), self.orch.picture_state
            )
            ui = ConfigUiOutput(ConfigUiConfig(enabled=True), Path("config.example.yaml"))
            ui._led_screens = self.screens
            app = Flask("mediainfo.outputs.config_ui", static_folder=None)
            app.register_blueprint(ui.build_http_blueprint("/config"), url_prefix="/config")
            self.client = app.test_client()

        def states(self):
            response = self.client.get("/config/api/preview/pixoo/screens")
            assert response.headers["Cache-Control"] == "no-store"
            return [s["state"] for s in response.get_json()["screens"]]

        def current(self, source=SMALL, status=200, **body):
            response = self.client.post(
                "/config/api/preview/pixoo/current",
                json={"source": source, **body},
                headers=HEADERS,
            )
            assert response.status_code == status
            assert response.headers["Cache-Control"] == "no-store"
            self.text = response.get_data(as_text=True)
            return response.get_json()

    lab = Lab()
    lab.cache = ImageCache(tmp_path / "devices")
    return lab


def pixels(preview):
    return Image.open(io.BytesIO(base64.b64decode(preview["image"]))).convert("RGB").tobytes()


def last_frame(output):
    frames = [p for p in output.sent if p["Command"] == "Draw/SendHttpGif"]
    return base64.b64decode(frames[-1]["PicData"])


@pytest.mark.parametrize("profile", ["legacy", "auto", "neon"])
@pytest.mark.parametrize("transparent", [False, True])
def test_both_sizes_match_what_the_devices_got(lab, art, profile, transparent):
    image = cover().resize((480, 480)).convert("RGBA")
    if transparent:
        image.putalpha(Image.linear_gradient("L").resize((480, 480)))
    small = Pixoo16Output(Pixoo16Config(ip="a", pixoo16_profile=profile), lab.cache)
    big = PixooOutput(PixooConfig(ip="b", palette_size=8), lab.cache)
    lab.start([Source("sonos", "music", "Song", [art("cover", image)])], [small, big])
    eventually(lambda: small.sent and big.sent and lab.states() == ["ready", "ready"])
    lab.orch.stop()
    lab.orch.join()
    sent = [list(small.sent), list(big.sent)]
    d = lab.current()
    assert [p["size"] for p in d["previews"]] == [16, 64]
    assert [pixels(p) for p in d["previews"]] == [last_frame(small), last_frame(big)]
    first = d["previews"][0]
    assert first["profile"] == profile and not first["pinned"] and not first["simulated"]
    assert (
        first["used_profile"] == profile if profile != "auto" else first["used_profile"] != "auto"
    )
    assert [small.sent, big.sent] == sent  # nothing was sent to a device


def test_saved_picture_wins_only_on_its_own_device(lab, art):
    one = Pixoo16Output(Pixoo16Config(ip="a"), lab.cache)
    two = Pixoo16Output(Pixoo16Config(ip="b", pixoo16_profile="neon"), lab.cache)
    lab.start([Source("sonos", "music", "Song", [art("cover")])], [one, two])
    eventually(lambda: lab.states() == ["ready", "ready"])
    data = one.shown.get()[0].path.read_bytes()
    pin = pin_path(lab.cache.cache_dir, "a", data)
    pin.parent.mkdir()
    Image.new("RGB", (16, 16), "lime").save(pin)
    files = sorted(lab.cache.cache_dir.rglob("*"))
    d = lab.current()["previews"]
    assert d[0]["pinned"] and pixels(d[0]) == bytes((0, 255, 0)) * 256
    assert d[1]["simulated"] and d[1]["type"] is None and d[1]["size"] == 64
    other = lab.current(targets={"16": {"type": "pixoo16", "instance_index": 1}})["previews"][0]
    assert not other["pinned"] and other["used_profile"] == "neon"
    assert lab.current(targets={"16": None})["previews"][0]["simulated"]
    assert sorted(lab.cache.cache_dir.rglob("*")) == files  # nothing written


@pytest.mark.parametrize(
    "body",
    [
        {"source": {"type": "pixoo", "instance_index": 7}},
        {"source": {"type": "pixoo16", "instance_index": -1}},
        {"source": {"type": "pixoo16", "instance_index": True}},
        {"source": {"type": "web", "instance_index": 0}},
        {"source": {"type": ["pixoo"], "instance_index": 0}},
        {"source": "/etc/passwd"},
        {"targets": {"16": BIG}},
        {"targets": {"32": None}},
        {"targets": []},
    ],
)
def test_unknown_screens_are_refused(lab, art, body):
    outputs = [
        Pixoo16Output(Pixoo16Config(ip="secret-ip"), lab.cache),
        PixooOutput(PixooConfig(ip="b"), lab.cache),
    ]
    lab.start([Source("sonos", "music", "Song", [art("cover")])], outputs)
    d = lab.current(**{"source": SMALL, **body}, status=400)
    assert d["ok"] is False and "secret-ip" not in lab.text


def test_without_any_pixoo():
    ui = ConfigUiOutput(ConfigUiConfig(enabled=True), Path("config.example.yaml"))
    app = Flask("mediainfo.outputs.config_ui", static_folder=None)
    app.register_blueprint(ui.build_http_blueprint(""))
    client = app.test_client()
    assert client.get("/api/preview/pixoo/screens").get_json()["screens"] == []
    response = client.post("/api/preview/pixoo/current", json={}, headers=HEADERS)
    assert response.status_code == 400 and response.headers["Cache-Control"] == "no-store"


def test_each_screen_has_its_own_picture_and_hitster_hides_only_music(lab, art):
    movie = Source("kodi", "movie", "Film", [art("poster", Image.new("RGB", (480, 480), "blue"))])
    song = Source("sonos", "music", "Hidden Title", [art("cover")])
    small = Pixoo16Output(Pixoo16Config(ip="a", allow_media_types=["music"]), lab.cache)
    big = PixooOutput(PixooConfig(ip="b"), lab.cache)
    lab.start([movie, song], [small, big])
    eventually(lambda: lab.states() == ["ready", "ready"])
    assert lab.current(SMALL)["previews"][0] != lab.current(BIG)["previews"][0]
    downloads = patch.object(lab.cache, "_download", side_effect=AssertionError)
    lab.orch.set_hitster_safe(True)
    with downloads:
        assert lab.states() == ["hidden", "ready"]
        assert lab.current(SMALL) == {
            "ok": True,
            "state": "hidden",
            "version": lab.current(SMALL)["version"],
            "previews": [],
        }
        assert lab.current(BIG)["previews"]
    listing = lab.client.get("/config/api/preview/pixoo/screens").get_data(as_text=True)
    assert "Hidden Title" not in lab.text + listing


def test_hitster_during_the_file_read(lab, art, monkeypatch):
    small = Pixoo16Output(Pixoo16Config(ip="a"), lab.cache)
    lab.start([Source("sonos", "music", "Song", [art("cover")])], [small])
    eventually(lambda: lab.states() == ["ready"])
    real = Path.read_bytes

    def read(path):
        data = real(path)
        lab.orch.set_hitster_safe(True)
        return data

    with monkeypatch.context() as m:
        m.setattr(Path, "read_bytes", read)
        d = lab.current()
    assert d["state"] == "hidden" and d["previews"] == []


def test_change_while_rendering(lab, art, monkeypatch):
    small = Pixoo16Output(Pixoo16Config(ip="a"), lab.cache)
    lab.start([Source("sonos", "music", "Song", [art("cover")])], [small])
    eventually(lambda: lab.states() == ["ready"])
    real = LedScreens.render

    def render(self, *args):
        preview = real(self, *args)
        small.shown.set(ShownPicture(("B",), Path("b.png")))
        return preview

    monkeypatch.setattr(LedScreens, "render", render)
    d = lab.current()
    assert d["state"] == "waiting" and d["previews"] == []


def test_missing_and_broken_files(lab, art):
    small = Pixoo16Output(Pixoo16Config(ip="a"), lab.cache)
    lab.start([Source("sonos", "music", "Song", [art("cover")])], [small])
    eventually(lambda: lab.states() == ["ready"])
    path = small.shown.get()[0].path
    path.write_bytes(b"not a picture")
    assert lab.current()["state"] == "unavailable"
    path.unlink()
    assert lab.current()["state"] == "unavailable"
    assert path.name not in lab.text


def test_an_old_picture_never_stands_in_for_a_new_song(lab, art):
    small = Pixoo16Output(Pixoo16Config(ip="a"), lab.cache)
    lab.start([Source("sonos", "music", "Song", [art("cover")])], [small])
    eventually(lambda: lab.states() == ["ready"])
    small.shown.set(ShownPicture(("another song",), small.shown.get()[0].path))
    assert lab.states() == ["waiting"]
    small.on_idle()
    assert small.shown.get()[0] is None
    small.shown.set(ShownPicture(("x",), Path("x")))
    small.stop()
    assert small.shown.get()[0] is None


def test_version_goes_up_only_for_another_picture():
    holder = PictureHolder()
    a = ShownPicture(("A",), Path("a"))
    seen = []
    for picture in (a, a, None, None, a):
        holder.set(picture)
        seen.append(holder.get()[1])
    assert seen == [1, 1, 2, 2, 3]


def test_listing_has_no_addresses(lab, art):
    lab.start(
        [Source("sonos", "music", "Song", [art("cover")])],
        [Pixoo16Output(Pixoo16Config(ip="secret-ip", label="Hall"), lab.cache)],
    )
    d = lab.client.get("/config/api/preview/pixoo/screens").get_json()
    assert d["screens"][0]["label"] == "Hall" and "secret-ip" not in json.dumps(d)

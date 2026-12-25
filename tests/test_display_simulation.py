"""The config UI's test mode: made-up playback on made-up screens."""

import datetime
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from flask import Flask

from mediainfo.config import ConfigUiConfig, PixooConfig, UlanziConfig
from mediainfo.configui.output import ConfigUiOutput
from mediainfo.configui.simulation import STEP_COUNT, VirtualScreen, default_screens, simulate


@pytest.fixture(autouse=True)
def sealed(monkeypatch):
    """No network, no device, no writing."""

    def refuse(*args, **kwargs):
        raise AssertionError("the simulation touched the outside world")

    for name in ("socket.socket.connect", "requests.sessions.Session.request"):
        monkeypatch.setattr(name, refuse)
    for name in ("write_bytes", "write_text", "mkdir", "unlink"):
        monkeypatch.setattr(Path, name, refuse)
    monkeypatch.setattr("mediainfo.cache.ImageCache.__init__", refuse)
    monkeypatch.setattr("mediainfo.outputs.pixoo.PixooOutput.__init__", refuse)


def states(result):
    return [s["diagnostics"]["delivery_state"] for s in result["screens"]]


def test_the_five_steps():
    a, b, film, bare, offline = (simulate(n) for n in range(1, STEP_COUNT + 1))
    assert all(r["simulated"] is True for r in (a, b, film, bare, offline))
    assert a["item"]["media_type"] == "music" and a["item"]["progress"] == 0.25
    assert states(a) == ["delivered"] * 3
    # Another song with the same cover is still another song.
    assert b["new_item"] and b["item"]["title"] != a["item"]["title"]
    assert [s["image"] for s in b["screens"]] == [s["image"] for s in a["screens"]]
    assert film["item"]["media_type"] == "movie" and film["item"]["genres"]
    assert "Song" not in json.dumps(film) and "Example Artist" not in json.dumps(film)
    assert states(bare) == ["no_artwork", "no_artwork", "delivered"]
    assert bare["screens"][2]["text"] and not bare["screens"][0]["image"]
    assert states(offline) == ["retrying", "delivered", "delivered"]
    assert offline["screens"][0]["diagnostics"]["retry_in_seconds"] == 2
    assert offline["screens"][1]["image"]


def test_same_input_same_pixels_even_at_the_same_time():
    expected = [simulate(n) for n in range(1, STEP_COUNT + 1)]
    with ThreadPoolExecutor(4) as pool:
        again = list(pool.map(simulate, [1, 2, 3, 4, 5] * 4))
    assert again == expected * 4


def test_filters_and_schedules_count():
    screens = [
        VirtualScreen("films", PixooConfig(allow_media_types=["movie"]), 64),
        VirtualScreen("no player", PixooConfig(deny_sources=["simulated player"]), 64),
        VirtualScreen("days", PixooConfig(active_hours="08:00-18:00"), 64),
        VirtualScreen("dark", UlanziConfig(screen_off_hours="22:00-06:00"), 0),
    ]

    def reasons(hour):
        result = simulate(1, datetime.time(hour), screens)
        assert all(
            not s["image"] or s["diagnostics"]["selection_reason"] == "selected"
            for s in result["screens"]
        )
        return [s["diagnostics"]["selection_reason"] for s in result["screens"]]

    assert reasons(12) == ["media_filtered", "source_filtered", "selected", "selected"]
    assert reasons(23) == ["media_filtered", "source_filtered", "outside_hours", "screen_off"]


@pytest.mark.parametrize("step", [0, 6, -1])
def test_unknown_step(step):
    with pytest.raises(ValueError):
        simulate(step)


def test_default_screens_are_new_each_time():
    default_screens()[0].config.palette_size = 2
    assert default_screens()[0].config.palette_size != 2


def test_endpoint_accepts_only_known_steps():
    ui = ConfigUiOutput(ConfigUiConfig(enabled=True), Path("config.example.yaml"))
    app = Flask("mediainfo.outputs.config_ui", static_folder=None)
    app.register_blueprint(ui.build_http_blueprint(""))
    client = app.test_client()
    d = client.get("/api/simulation?scenario=demo&step=5").get_json()
    assert d["ok"] and d["step"] == 5 and d["simulated"]
    for query in ("", "?scenario=demo", "?scenario=demo&step=6", "?scenario=demo&step=1x"):
        assert client.get("/api/simulation" + query).status_code == 400
    assert client.get("/api/simulation?scenario=../x&step=1").status_code == 400

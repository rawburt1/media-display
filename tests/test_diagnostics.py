"""Why an output shows what it shows (/health's outputs[].diagnostics)."""

import datetime
import json
import threading

import pytest

from mediainfo.config import Config, PixooConfig
from mediainfo.configui.ui_builder import build_components
from mediainfo.diagnostics import delivery_state, selection_reason
from mediainfo.health import make_health_provider
from mediainfo.models import Artwork, NowPlaying
from mediainfo.output_filter import filter_reason, passes_filter
from mediainfo.outputs.pixoo import PixooOutput
from tests.test_hitster_safe import Screen, Source, picture, run  # noqa: F401
from tests.test_playback_workers import eventually

NIGHT = datetime.time(1, 30)
DAY = datetime.time(12, 0)
SONG = NowPlaying("sonos", "music", "Hidden Title", "Artist")


def diagnose(orch, index=0):
    return orch.get_health()["output_diagnostics"][index]


def reasons(orch):
    return [
        d["selection_reason"] for _, d in sorted(orch.get_health()["output_diagnostics"].items())
    ]


@pytest.mark.parametrize(
    "rules, reason",
    [
        ({}, None),
        ({"deny_media_types": ["music"], "allow_media_types": ["music"]}, "media_filtered"),
        ({"deny_sources": ["sonos"], "allow_sources": ["sonos"]}, "source_filtered"),
        ({"allow_media_types": ["movie"]}, "media_filtered"),
        ({"allow_sources": ["kodi"]}, "source_filtered"),
        ({"active_hours": "22:00-06:00"}, "outside_hours"),
        ({"active_hours": "22:00-06:00", "deny_sources": ["sonos"]}, "source_filtered"),
    ],
)
def test_filter_reason(rules, reason):
    config = PixooConfig(**rules)
    assert filter_reason(SONG, config, DAY) == reason
    if not rules.get("active_hours"):
        assert passes_filter(SONG, config) is (reason is None)


def test_two_screens_with_different_schedules_get_different_reasons(tmp_path):
    awake = PixooOutput(PixooConfig(active_hours="22:00-06:00"), None)
    dark = PixooOutput(PixooConfig(screen_off_hours="23:00-06:00"), None)
    assert selection_reason(awake, SONG, None, NIGHT) == "selected"
    assert selection_reason(dark, SONG, None, NIGHT) == "screen_off"
    assert selection_reason(awake, SONG, None, DAY) == "outside_hours"
    assert selection_reason(dark, SONG, None, DAY) == "selected"
    # The schedule explains a dark screen when nothing plays, too.
    assert selection_reason(awake, None, None, DAY) == "outside_hours"
    assert selection_reason(dark, None, None, NIGHT) == "screen_off"
    assert selection_reason(dark, None, None, DAY) == "no_source"


def test_unknown_and_final_states():
    known = dict(
        failed=False,
        retry_scheduled=False,
        pending=False,
        lacks_picture=False,
        enriching=False,
        outcome=None,
    )
    assert delivery_state("selected", **known) is None
    assert delivery_state("selected", **{**known, "failed": True}) == "failed"
    assert delivery_state("screen_off", **{**known, "failed": True}) == "idle"


def test_reason_is_about_the_highest_priority_source(run, picture):  # noqa: F811
    movie = Source("kodi", "movie", "Film", [picture])
    song = Source("sonos", "music", "Song", [picture])
    everything, music, episodes = Screen(), Screen(allow=["music"]), Screen(allow=["episode"])
    orch = run([movie, song], [everything, music, episodes])
    eventually(lambda: everything.shown and music.shown)
    # The later song was picked for the second screen, so it isn't "filtered".
    assert reasons(orch) == ["selected", "selected", "media_filtered"]


def test_nothing_playing(run):  # noqa: F811
    source = Source("sonos", "music", "Song")
    source.get_now_playing = lambda: None
    orch = run([source], [Screen()])
    eventually(lambda: orch.get_health()["seconds_since_last_successful_tick"] is not None)
    d = diagnose(orch)
    assert d["selection_reason"] == "no_source" and d["delivery_state"] == "idle"
    assert d["retry_in_seconds"] is None and d["last_success_ago_seconds"] is None


@pytest.mark.parametrize("on_from_start", [False, True])
def test_hidden_music_is_explained_without_naming_it(run, picture, on_from_start):  # noqa: F811
    song = Source("sonos", "music", "Hidden Title", [picture])
    movie = Source("kodi", "movie", "Film", [picture])
    films, songs = Screen(), Screen(allow=["music"])
    if on_from_start:
        song.gate.clear()
    orch = run([song, movie], [films, songs])
    if on_from_start:
        song.entered.wait(3)
        orch.set_hitster_safe(True)
        song.gate.set()
    else:
        eventually(lambda: songs.shown)
        assert reasons(orch) == ["selected", "selected"]
        orch.set_hitster_safe(True)
        assert reasons(orch)[1] == "hidden_music"  # at once, before the poll
    eventually(lambda: films.shown == "Film")
    eventually(lambda: reasons(orch) == ["selected", "hidden_music"])
    config = Config.from_dict({})
    health = make_health_provider(orch, config, orch.outputs)()
    assert "Hidden Title" not in json.dumps(health)
    assert health["outputs"][1]["diagnostics"]["delivery_state"] == "idle"
    orch.set_hitster_safe(False)
    eventually(lambda: reasons(orch) == ["selected", "selected"])


def test_hitster_alone_does_not_mean_that_music_is_hidden(run, picture):  # noqa: F811
    orch = run([Source("kodi", "movie", "Film", [picture])], [Screen(), Screen(allow=["music"])])
    orch.set_hitster_safe(True)
    eventually(lambda: reasons(orch) == ["selected", "media_filtered"])


class Flaky(Screen):
    retry_delivery = True

    def __init__(self):
        super().__init__()
        self.broken = True

    def update(self, item, artwork, path):
        if self.broken:
            raise ConnectionError("no route to 192.168.1.35")
        super().update(item, artwork, path)


def test_failure_retry_and_recovery_per_screen(run, picture, monkeypatch):  # noqa: F811
    monkeypatch.setattr("mediainfo.orchestrator._OUTPUT_DELAYS", (0.6,))
    good, bad = Screen(), Flaky()
    orch = run([Source("sonos", "music", "Song", [picture])], [good, bad])
    eventually(lambda: diagnose(orch, 1)["delivery_state"] == "retrying")
    eventually(lambda: diagnose(orch, 0)["delivery_state"] == "delivered")
    failing = diagnose(orch, 1)
    assert 0 <= failing["retry_in_seconds"] <= 0.6
    assert failing["last_success_ago_seconds"] is None
    assert diagnose(orch, 0)["retry_in_seconds"] is None
    assert diagnose(orch, 0)["last_success_ago_seconds"] is not None
    assert "192.168" not in json.dumps(failing)
    bad.broken = False
    eventually(lambda: diagnose(orch, 1)["delivery_state"] == "delivered")
    assert diagnose(orch, 1)["retry_in_seconds"] is None


def test_waiting_for_and_missing_pictures(run, picture):  # noqa: F811
    class Lookup:
        gate = threading.Event()

        def enrich(self, item):
            self.gate.wait(5)

    lookup = Lookup()
    orch = run([Source("sonos", "music", "Song")], [Screen()], enrichers=[lookup])
    try:
        eventually(lambda: diagnose(orch)["delivery_state"] == "waiting_artwork")
    finally:
        lookup.gate.set()
    eventually(lambda: diagnose(orch)["delivery_state"] == "no_artwork")
    assert diagnose(orch)["last_success_ago_seconds"] is None


def test_a_picture_that_cannot_be_fetched_is_not_a_success(run, tmp_path):  # noqa: F811
    gone = Artwork(url=(tmp_path / "gone.jpg").as_uri())
    screen = Screen()
    orch = run([Source("sonos", "music", "Song", [gone])], [screen])
    eventually(lambda: screen.log == [None] and diagnose(orch)["delivery_state"] == "no_artwork")
    assert diagnose(orch)["last_success_ago_seconds"] is None


def test_pending_until_the_screen_is_done(run, picture):  # noqa: F811
    screen = Screen()
    screen.gate.clear()
    orch = run([Source("sonos", "music", "Song", [picture])], [screen])
    assert screen.entered.wait(3)
    assert diagnose(orch)["delivery_state"] == "pending"
    screen.gate.set()
    eventually(lambda: diagnose(orch)["delivery_state"] == "delivered")


def test_config_ui_lists_every_running_screen_in_order():
    waiting, shown = {"delivery_state": "retrying"}, {"delivery_state": "delivered"}
    health = {
        "outputs": [
            {"type": "pixoo", "status": "ok", "instance_index": 1, "diagnostics": shown},
            {"type": "pixoo", "status": "error", "instance_index": 0, "diagnostics": waiting},
            {"type": "ulanzi", "status": "disabled", "instance_index": 0},
            {"type": "folder", "status": "ok", "instance_index": 0, "label": "Photos"},
        ]
    }
    components = {c.id: c for c in build_components({}, {}, {}, {}, {}, {}, health)}
    pixoo = components["outputs.pixoo"].screens
    assert [(s["instance_index"], s["diagnostics"]) for s in pixoo] == [(0, waiting), (1, shown)]
    assert components["outputs.ulanzi"].screens == []
    assert components["outputs.folder"].screens == [
        {"instance_index": 0, "label": "Photos", "diagnostics": None}
    ]

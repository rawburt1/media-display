"""Home Assistant's "next image" and "refresh artwork" act at once: these run
a poll loop that otherwise sleeps for a minute."""

import threading
import time

import pytest
from PIL import Image

from mediainfo.models import Artwork
from mediainfo.stores.history import PlaybackHistory
from tests.test_hitster_safe import Screen, Source, run  # noqa: F401
from tests.test_playback_workers import eventually


class Pictures(Screen):
    def update(self, item, artwork, path):
        self.log.append(artwork.label)


class SlowEnricher:
    def __init__(self):
        self.started = threading.Event()
        self.gate = threading.Event()
        self.gate.set()
        self.runs = 0

    def enrich(self, item):
        self.runs += 1
        self.started.set()
        self.gate.wait(5)


@pytest.fixture
def pictures(tmp_path):
    images = []
    for color in ("red", "blue"):
        path = tmp_path / f"{color}.jpg"
        Image.new("RGB", (480, 480), color).save(path)
        images.append(Artwork(url=path.as_uri(), label=color))
    return images


def settle(screen, seconds=0.2):
    """Wait until nothing more has been drawn for a while."""
    count = -1
    while count != len(screen.log):
        count = len(screen.log)
        time.sleep(seconds)


def test_next_image_is_shown_at_once_without_polling(run, pictures, tmp_path):  # noqa: F811
    source, screen = Source("sonos", "music", "Song", pictures), Pictures()
    history = PlaybackHistory(tmp_path / "history.json")
    orch = run([source], [screen], history=history)
    eventually(lambda: screen.shown in ("red", "blue"))
    settle(screen)
    first, drawn, polled = screen.shown, len(screen.log), orch._health.last_tick_at
    rows = len(history.list())

    started = time.monotonic()
    orch.request_rotation_now()
    eventually(lambda: screen.shown != first)
    assert time.monotonic() - started < 1

    settle(screen)
    assert len(screen.log) == drawn + 1  # one press, one picture
    assert source.polls == 1
    assert orch._health.last_tick_at == polled
    assert len(history.list()) == rows


def test_refresh_starts_at_once_and_only_once(run, pictures):  # noqa: F811
    source, screen, enricher = (
        Source("sonos", "music", "Song", pictures),
        Pictures(),
        SlowEnricher(),
    )
    orch = run([source], [screen, Pictures()], enrichers=[enricher])
    eventually(lambda: enricher.runs == 1 and not orch._jobs.jobs)
    enricher.started.clear()
    enricher.gate.clear()
    try:
        orch.request_artwork_refresh()
        assert enricher.started.wait(1)
        assert enricher.runs == 2
        # A slow lookup doesn't hold up the other button.
        settle(screen)
        shown = screen.shown
        orch.request_rotation_now()
        eventually(lambda: screen.shown != shown)
    finally:
        enricher.gate.set()
    assert source.polls == 1


def test_both_commands_in_one_go(run, pictures):  # noqa: F811
    source, screen, enricher = (
        Source("sonos", "music", "Song", pictures),
        Pictures(),
        SlowEnricher(),
    )
    orch = run([source], [screen], enrichers=[enricher])
    eventually(lambda: enricher.runs == 1 and not orch._jobs.jobs and screen.shown)
    settle(screen)
    drawn = len(screen.log)
    orch._refresh_artwork_requested.set()  # not woken yet
    orch.request_rotation_now()
    eventually(lambda: enricher.runs == 2 and len(screen.log) > drawn)
    assert not orch._refresh_artwork_requested.is_set()
    assert not orch._rotate_now_requested.is_set()


def test_a_command_during_a_poll_is_not_lost(run, pictures):  # noqa: F811
    source, screen = Source("sonos", "music", "Song", pictures), Pictures()
    source.gate.clear()
    orch = run([source], [screen])
    assert source.entered.wait(3)
    orch.request_rotation_now()
    source.gate.set()
    eventually(lambda: screen.shown is not None)
    eventually(lambda: not orch._rotate_now_requested.is_set())
    assert source.polls == 1


def test_commands_leave_idle_and_filtered_screens_alone(run, pictures):  # noqa: F811
    source = Source("sonos", "music", "Song", pictures)
    films, songs = Pictures(allow=["movie"]), Pictures()
    orch = run([source], [films, songs])
    eventually(lambda: songs.shown and films.log)
    settle(songs)
    before, shown = list(films.log), songs.shown
    orch.request_rotation_now()
    eventually(lambda: songs.shown != shown)
    assert films.log == before


def test_commands_do_not_bring_back_a_hidden_song(run, pictures):  # noqa: F811
    source, screen = Source("sonos", "music", "Song", pictures), Pictures()
    orch = run([source], [screen])
    eventually(lambda: screen.shown)
    orch.set_hitster_safe(True)
    orch.request_rotation_now()
    orch.request_artwork_refresh()
    eventually(lambda: screen.shown is None)
    eventually(lambda: not orch._refresh_artwork_requested.is_set())
    settle(screen)
    assert screen.shown is None


def test_a_failing_command_does_not_postpone_the_next_poll(run, pictures, monkeypatch):  # noqa: F811
    source, screen = Source("sonos", "music", "Song", pictures), Pictures()
    orch = run([source], [screen])
    eventually(lambda: screen.shown)
    waits = []
    real = orch._wake.wait
    monkeypatch.setattr(orch._wake, "wait", lambda t=None: waits.append(t) or real(t))
    monkeypatch.setattr(orch, "_refresh_artwork", lambda: 1 / 0)
    time.sleep(0.2)
    orch.request_artwork_refresh()
    eventually(lambda: waits)
    assert waits[-1] < 59.95
    assert orch._health.consecutive_tick_failures == 0

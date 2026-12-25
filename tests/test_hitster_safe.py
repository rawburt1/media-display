"""Hitster-safe mode against a running poll loop and its output workers."""

import threading
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from PIL import Image

import mediainfo.__main__ as app
from mediainfo.cache import ImageCache
from mediainfo.config import Config
from mediainfo.models import Artwork, NowPlaying
from mediainfo.orchestrator import Orchestrator
from mediainfo.outputs.base import Output
from mediainfo.stores.history import PlaybackHistory
from tests.test_playback_workers import eventually


class Source:
    last_poll_failed = False
    availability_reason = None

    def __init__(self, name, media_type, title, images=()):
        self.name = name
        self.item = NowPlaying(name, media_type, title, "Artist", images=list(images))
        self.polls = 0
        self.entered = threading.Event()
        self.gate = threading.Event()
        self.gate.set()

    def get_now_playing(self):
        self.polls += 1
        if not self.gate.is_set():
            self.entered.set()
            self.gate.wait(5)
        return NowPlaying(**{**vars(self.item), "images": list(self.item.images)})

    def health_check(self):
        return None


class Screen(Output):
    """Records what it shows, in order. `block` holds up the next picture."""

    name = "test"

    def __init__(self, **rules):
        self.config = SimpleNamespace(
            allow_media_types=rules.get("allow", []),
            deny_media_types=[],
            allow_sources=[],
            deny_sources=[],
            active_hours="",
            idle_when_filtered=False,
        )
        self.log = []
        self.entered = threading.Event()
        self.gate = threading.Event()
        self.gate.set()

    def update(self, item, artwork, path):
        if not self.gate.is_set():
            self.entered.set()
            self.gate.wait(5)
        self.log.append(item.title)

    def on_idle(self):
        self.log.append(None)

    @property
    def shown(self):
        return self.log[-1] if self.log else None


@pytest.fixture
def picture(tmp_path):
    path = tmp_path / "source.jpg"
    Image.new("RGB", (480, 480), "red").save(path)
    return Artwork(url=path.as_uri())


@pytest.fixture
def run(tmp_path):
    """Start orchestrators that poll once a minute and hardly ever let go of
    a stopped song - anything quicker is Hitster-safe mode's own doing."""
    started = []

    def start(sources, screens, **kw):
        orch = Orchestrator(
            sources,
            kw.pop("enrichers", []),
            screens,
            ImageCache(tmp_path / "cache"),
            poll_interval_seconds=60,
            rotation_interval_seconds=3600,
            nothing_playing_grace_seconds=600,
            **kw,
        )
        orch.start(manage_sources=False)
        started.append((orch, sources, screens))
        return orch

    yield start
    for orch, sources, screens in started:
        for thing in (*sources, *screens):
            thing.gate.set()
        orch.stop()
        orch.join()


def settled(orch, source, polls):
    """The poll loop has read the source again and every worker is done."""
    eventually(lambda: source.polls >= polls and not orch._hitster_changed.is_set())
    # A no-op that waits its turn behind whatever each worker is doing.
    for worker in orch._workers.values():
        done = threading.Event()

        def reached(worker=worker, done=done):
            # The poll loop's flush() may replace a waiting tick, so ask again
            # until one has run. A real tick already waiting still runs first.
            with worker._condition:
                if worker._tick is None:
                    worker._tick = done.set
                elif worker._tick != done.set:
                    worker._tick = lambda tick=worker._tick: (tick(), done.set())
                worker._condition.notify()
            return done.wait(0.05)

        eventually(reached)


def test_song_disappears_and_returns_at_once_and_film_is_untouched(run, picture):
    song = Source("sonos", "music", "Song", [picture])
    film = Source("plex", "movie", "Film", [picture])
    music_screen, film_screen = Screen(allow=["music"]), Screen(allow=["movie"])
    orch = run([song, film], [music_screen, film_screen])
    eventually(lambda: music_screen.shown == "Song" and film_screen.shown == "Film")

    orch.set_hitster_safe(True)
    eventually(lambda: music_screen.shown is None)
    settled(orch, song, 2)
    assert orch._groups[0].current is None
    health = orch.get_health()
    assert health["now_playing"]["title"] == "Film"
    assert health["output_now_playing"][0] is None

    orch.set_hitster_safe(False)
    eventually(lambda: music_screen.shown == "Song")
    settled(orch, song, 3)
    assert set(film_screen.log) == {"Film"}


def test_lower_priority_film_takes_over_from_the_song(run, picture):
    screen = Screen()
    orch = run(
        [Source("sonos", "music", "Song", [picture]), Source("plex", "movie", "Film", [picture])],
        [screen],
    )
    eventually(lambda: screen.shown == "Song")
    orch.set_hitster_safe(True)
    eventually(lambda: screen.shown == "Film")


def test_ordinary_pause_keeps_its_grace_period(run, picture):
    song, screen = Source("sonos", "music", "Song", [picture]), Screen()
    orch = run([song], [screen])
    eventually(lambda: screen.shown == "Song")
    with patch.object(song, "get_now_playing", return_value=None) as poll:
        orch._tick()
        assert poll.called
    assert orch._groups[0].current is not None and screen.shown == "Song"


def test_song_is_cleared_while_a_source_blocks_polling(run, picture):
    song, screen = Source("sonos", "music", "Song", [picture]), Screen()
    orch = run([song], [screen])
    eventually(lambda: screen.shown == "Song")
    song.gate.clear()
    # Make the loop poll again; the source now hangs.
    orch.set_hitster_safe(True)
    orch.set_hitster_safe(False)
    assert song.entered.wait(3)
    eventually(lambda: screen.shown is None)
    before = len(screen.log)

    orch.set_hitster_safe(True)
    assert orch.get_health()["now_playing"] is None
    assert orch.get_health()["output_now_playing"] == {0: None}
    song.gate.set()
    settled(orch, song, 3)
    # The song read before the switch was not shown after it.
    assert "Song" not in screen.log[before:]


def test_song_read_before_the_switch_is_not_logged_in_history(run, picture, tmp_path):
    song, screen = Source("sonos", "music", "Song", [picture]), Screen()
    song.gate.clear()
    history = PlaybackHistory(str(tmp_path / "history.db"))
    orch = run([song], [screen], history=history)
    assert song.entered.wait(3)
    orch.set_hitster_safe(True)
    song.gate.set()
    settled(orch, song, 2)
    assert "Song" not in screen.log
    assert history.list() == []


def test_late_lookup_does_not_publish_the_song(run, picture):
    entered, release = threading.Event(), threading.Event()

    def enrich(item):
        entered.set()
        release.wait(5)
        item.summary = "late"

    song, screen = Source("sonos", "music", "Song", [picture]), Screen()
    orch = run([song], [screen], enrichers=[SimpleNamespace(enrich=enrich)])
    try:
        assert entered.wait(3)
        eventually(lambda: screen.shown == "Song")
        orch.set_hitster_safe(True)
        eventually(lambda: screen.shown is None)
        before = len(screen.log)
        jobs = list(orch._jobs.jobs.values())
        release.set()
        for job in jobs:
            eventually(job.future.done)
        settled(orch, song, 2)
        assert "Song" not in screen.log[before:]
    finally:
        release.set()


@pytest.mark.parametrize("switched_back", [False, True])
def test_slow_picture_download_is_dropped(run, picture, switched_back):
    song, screen = Source("sonos", "music", "Song", [picture]), Screen()
    entered, release = threading.Event(), threading.Event()
    real, calls = ImageCache.get_transformed_path, []

    def slow(self, path, pipeline):
        calls.append(path)
        if len(calls) == 1:
            entered.set()
            release.wait(5)
        return real(self, path, pipeline)

    with patch.object(ImageCache, "get_transformed_path", slow):
        orch = run([song], [screen])
        try:
            assert entered.wait(3)
            orch.set_hitster_safe(True)
            if switched_back:
                orch.set_hitster_safe(False)
            assert screen.log == []
            release.set()
            settled(orch, song, 2)
        finally:
            release.set()
    if switched_back:
        # Shown once, by the new delivery - after the clearing, not before it.
        assert screen.log.count("Song") == 1 and screen.shown == "Song"
    else:
        assert "Song" not in screen.log


def test_clearing_follows_a_picture_already_being_sent(run, picture):
    song = Source("sonos", "music", "Song", [picture])
    film = Source("plex", "movie", "Film", [picture])
    screen = Screen()
    screen.gate.clear()
    orch = run([song, film], [screen])
    assert screen.entered.wait(3)
    orch.set_hitster_safe(True)
    eventually(lambda: film.polls >= 1 and not orch._hitster_changed.is_set())
    screen.gate.set()
    eventually(lambda: screen.shown == "Film")
    # The film waiting in line did not push the clearing out.
    assert screen.log[:3] == ["Song", None, "Film"]


def test_failed_clearing_is_retried_and_reported(run, picture):
    song, screen = Source("sonos", "music", "Song", [picture]), Screen()
    screen.retry_delivery = True
    real, calls = screen.on_idle, []

    def flaky():
        calls.append(1)
        if len(calls) == 1:
            raise OSError("offline")
        real()

    screen.on_idle = flaky
    with patch("mediainfo.orchestrator._OUTPUT_DELAYS", (0.01,)):
        orch = run([song], [screen])
        eventually(lambda: screen.shown == "Song")
        orch.set_hitster_safe(True)
        eventually(lambda: screen.shown is None)
        eventually(lambda: not orch.get_health()["output_errors"])


# -- across a config reload ------------------------------------------------


def _config(tmp_path, generation=0):
    return Config.from_dict(
        {
            "library": {"db_path": str(tmp_path / "library.db")},
            "cache": {"dir": str(tmp_path / "cache")},
            "rotation_interval_seconds": 3600 + generation,
            "poll_interval_seconds": 60,
        }
    )


@pytest.mark.parametrize("fails", [False, True])
@pytest.mark.parametrize("enabled", [False, True])
def test_switch_during_reload_reaches_the_active_runtime(tmp_path, picture, enabled, fails):
    """`enabled` is what a web/MQTT callback from before the reload switches
    to, after the new orchestrator was prepared and before it starts."""
    song, film = (
        Source("sonos", "music", "Song", [picture]),
        Source("plex", "movie", "Film", [picture]),
    )
    screens = [Screen(allow=["music"]), Screen(allow=["movie"])]
    attached = []

    with patch.object(app, "build_sources", lambda config, reuse=None: [song, film]):
        live = app._apply_config(_config(tmp_path), screens)
        try:
            old = live.state.orch
            eventually(lambda: screens[0].shown == "Song")
            old.set_hitster_safe(not enabled)
            eventually(lambda: screens[0].shown == ("Song" if enabled else None))

            def attach(outputs, services):
                attached.append(services)
                if len(attached) == 1:
                    old.set_hitster_safe(enabled)
                    if fails:
                        raise RuntimeError("attach failed")

            with patch.object(app, "attach_services", attach):
                if fails:
                    with pytest.raises(RuntimeError, match="attach failed"):
                        app._apply_config(_config(tmp_path, 1), screens, previous=live)
                else:
                    live = app._apply_config(_config(tmp_path, 1), screens, previous=live)
            new = live.state.orch
            assert new is not old
            assert new.get_hitster_safe() is enabled
            eventually(lambda: screens[0].shown == (None if enabled else "Song"))
            eventually(lambda: new._groups[1].current is not None)
            assert set(screens[1].log) == {"Film"}

            # A callback that outlived the reload still works.
            old.set_hitster_safe(not enabled)
            eventually(lambda: screens[0].shown == ("Song" if enabled else None))
        finally:
            live.stop()
            live.close_stores()

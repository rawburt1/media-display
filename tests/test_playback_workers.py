"""Integration tests for the running poll loop and its worker boundaries."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from PIL import Image

from mediainfo.cache import ImageCache
from mediainfo.config import Config, EspDisplayConfig, PixooConfig
from mediainfo.models import Artwork, NowPlaying
from mediainfo.orchestrator import Orchestrator
from mediainfo.outputs.base import Output
from mediainfo.outputs.esp_display import EspDisplayOutput
from mediainfo.outputs.pixoo import PixooOutput
from mediainfo.reload_plan import compute_reload_plan
from mediainfo.stores.history import PlaybackHistory


class Source:
    name = "sonos"

    def __init__(self, path):
        self.path = path
        self.title = "A"
        self.polls = 0

    def get_now_playing(self):
        self.polls += 1
        return NowPlaying(
            self.name,
            "music",
            self.title,
            "Artist",
            images=[Artwork(url=self.path.as_uri())],
            position_seconds=self.polls,
        )


class Screen(Output):
    name = "test"

    def __init__(self):
        self.frames = []

    def update(self, item, artwork, path):
        self.frames.append(item)


def eventually(predicate, timeout=3):
    end = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > end:
            pytest.fail("Timed out waiting for worker")
        time.sleep(0.005)


@pytest.fixture
def source(tmp_path, monkeypatch):
    monkeypatch.setattr("mediainfo.orchestrator_artwork.random.uniform", lambda a, b: 0)
    path = tmp_path / "source.jpg"
    Image.new("RGB", (480, 480), "red").save(path)
    return Source(path)


def build(tmp_path, source, screens, enrichers=(), **kw):
    return Orchestrator(
        [source],
        list(enrichers),
        screens,
        ImageCache(tmp_path / "cache"),
        poll_interval_seconds=0.03,
        rotation_interval_seconds=3600,
        **kw,
    )


@contextmanager
def running(app, release):
    app.start()
    try:
        yield
    finally:
        release.set()
        app.stop()
        app.join()
    assert all(not w.thread.is_alive() for w in app._workers.values())


def test_live_pixoo_and_esp_show_source_while_lookup_blocks(tmp_path, source):
    started, release = threading.Event(), threading.Event()

    def lookup(item):
        started.set()
        release.wait(5)
        item.summary = "done"

    esp = EspDisplayOutput(EspDisplayConfig())
    pixoo = PixooOutput(PixooConfig(ip="192.0.2.1"), ImageCache(tmp_path / "pixoo"))
    app = build(tmp_path, source, [pixoo, esp], [SimpleNamespace(enrich=lookup)])
    with (
        patch.object(pixoo, "_post", return_value={"error_code": 0}) as send,
        running(app, release),
    ):
        assert started.wait(2)
        eventually(lambda: esp.snapshot()[2] is not None and source.polls >= 3)
        eventually(
            lambda: any(c.args[0]["Command"] == "Draw/SendHttpGif" for c in send.call_args_list)
        )
        first = esp.snapshot()[2]
        assert first.summary == ""
        release.set()
        eventually(lambda: esp.snapshot()[2].summary == "done")
        assert esp.snapshot()[2].position_seconds >= 3
        assert first.summary == ""


def test_slow_device_coalesces_to_latest_without_stalling_peer(tmp_path, source):
    blocked, release = threading.Event(), threading.Event()
    slow, fast = Screen(), Screen()
    threads = set()
    original = slow.update

    def send(item, artwork, path):
        threads.add(threading.get_ident())
        original(item, artwork, path)
        if item.title == "A":
            blocked.set()
            release.wait(5)

    slow.update = send
    slow.on_schedule_tick = lambda: threads.add(threading.get_ident())
    app = build(tmp_path, source, [slow, fast])
    with running(app, release):
        assert blocked.wait(2)
        source.title = "B"
        eventually(lambda: fast.frames and fast.frames[-1].title == "B")
        source.title = "C"
        eventually(lambda: fast.frames[-1].title == "C")
        release.set()
        eventually(lambda: slow.frames[-1].title == "C")
        assert [x.title for x in slow.frames] == ["A", "C"]
        assert len(threads) == 1


def test_late_answer_after_a_b_a_cannot_replace_the_latest_play(tmp_path, source):
    started, release, finished = threading.Event(), threading.Event(), threading.Event()
    screen = Screen()

    def lookup(item):
        if not started.is_set():
            started.set()
            release.wait(5)
            item.summary = "stale"
            finished.set()
        else:
            item.summary = "new " + item.title

    app = build(tmp_path, source, [screen], [SimpleNamespace(enrich=lookup)])
    with running(app, release):
        assert started.wait(2)
        source.title = "B"
        eventually(lambda: any(i.summary == "new B" for i in screen.frames))
        source.title = "A"
        eventually(lambda: any(i.summary == "new A" for i in screen.frames))
        release.set()
        assert finished.wait(2)
        polls = source.polls
        eventually(lambda: source.polls > polls + 1)
        assert all(i.summary != "stale" for i in screen.frames)
        assert screen.frames[-1].summary == "new A"


def test_budget_caps_whole_chain_and_isolates_timed_out_work(tmp_path, source):
    release, finished = threading.Event(), threading.Event()
    last = Mock()

    def slow(item):
        item.ids["bad"] = "partial"
        release.wait(5)
        item.images[0].label = "late change"
        finished.set()

    app = build(
        tmp_path,
        source,
        [],
        [SimpleNamespace(enrich=slow), last],
        enrichment_deadline_seconds=2,
        enrichment_budget_seconds=0.12,
    )
    item = source.get_now_playing()
    start = time.monotonic()
    try:
        app._artwork.enrich_item(item)
        assert time.monotonic() - start < 1
    finally:
        release.set()
    assert finished.wait(2)
    last.enrich.assert_not_called()
    assert item.ids == {}
    assert item.images[0].label == ""


def test_live_enrichment_dependencies_and_history(tmp_path, source):
    screen = Screen()
    release = threading.Event()
    history = PlaybackHistory(str(tmp_path / "history.sqlite"))

    def artwork(item):
        item.ids["artist"] = "1234"

    def text(item):
        item.summary = item.ids["artist"]
        item.album = "Found"

    app = build(
        tmp_path,
        source,
        [screen],
        [SimpleNamespace(enrich=artwork)],
        text_enrichers=[SimpleNamespace(enrich=text)],
        history=history,
    )
    try:
        with running(app, release):
            eventually(lambda: screen.frames and screen.frames[-1].summary == "1234")
            eventually(lambda: history.list()[0]["album"] == "Found")
            assert len(history.list()) == 1
    finally:
        history.close()


def test_shared_cache_coalesces_cold_miss_and_recovers_after_failure(tmp_path):
    cache = ImageCache(tmp_path)
    release = threading.Event()
    art = Artwork("https://example.com/album")
    path = tmp_path / "image.jpg"

    def download(*_):
        release.wait(5)
        raise OSError("offline")

    with (
        patch.object(cache, "_download", side_effect=download) as fetch,
        ThreadPoolExecutor(5) as pool,
    ):
        # Count actual waiters so a late caller cannot accidentally become a new owner.
        first = pool.submit(cache.get_path, art)
        eventually(lambda: fetch.called)
        shared = next(iter(cache._fetches.values()))
        with patch.object(shared, "result", wraps=shared.result) as wait:
            others = [pool.submit(cache.get_path, art) for _ in range(4)]
            try:
                eventually(lambda: wait.call_count == 4)
            finally:
                release.set()
            for future in [first, *others]:
                with pytest.raises(OSError, match="offline"):
                    future.result()
        assert fetch.call_count == 1
        fetch.side_effect = None
        fetch.return_value = path
        assert cache.get_path(art) == path
        assert fetch.call_count == 2


def test_prefetch_has_fixed_concurrency_and_collapses_duplicate_urls(tmp_path, source):
    app = build(tmp_path, source, [])
    item = source.get_now_playing()
    item.images = [Artwork(f"https://example.com/{i}") for i in range(12)] * 2
    release = threading.Event()
    with patch.object(app.cache, "get_path", side_effect=lambda *a, **k: release.wait(5)) as get:
        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(app._artwork.prefetch_images, item)
            try:
                eventually(lambda: get.call_count >= 4)
                assert get.call_count == 4
            finally:
                release.set()
            future.result()
        assert get.call_count == 12


def test_enrichment_budget_config_reload():
    old = Config.from_dict({})
    new = Config.from_dict({"enrichment_budget_seconds": 18})
    assert old.enrichment_budget_seconds == 45
    assert new.enrichment_budget_seconds == 18
    assert compute_reload_plan(old, new).orchestrator_dirty
    for bad in (0, -1, "nan", "inf"):
        with pytest.raises(ValueError):
            Config.from_dict({"enrichment_budget_seconds": bad})


def test_stale_download_finishing_after_skip_is_not_sent(tmp_path, source):
    blocked, release = threading.Event(), threading.Event()
    screen = Screen()
    app = build(tmp_path, source, [screen])
    real_transform = app.cache.get_transformed_path

    def transform(path, pipeline):
        if not blocked.is_set():
            blocked.set()
            release.wait(5)
        return real_transform(path, pipeline)

    with (
        patch.object(app.cache, "get_transformed_path", side_effect=transform),
        running(app, release),
    ):
        assert blocked.wait(2)
        source.title = "B"
        eventually(lambda: app._workers[0].revision >= 2)
        release.set()
        eventually(lambda: screen.frames)
        assert [i.title for i in screen.frames] == ["B"]


def test_async_retry_uses_latest_route_and_clears_error(tmp_path, source, monkeypatch):
    monkeypatch.setattr("mediainfo.orchestrator._OUTPUT_DELAYS", (0.25,))
    screen = Screen()
    screen.retry_delivery = True
    send = Mock(side_effect=[OSError("unreachable"), None])
    screen.update = send
    app = build(tmp_path, source, [screen])
    with running(app, threading.Event()):
        eventually(lambda: 0 in app.get_health()["output_errors"])
        source.title = "B"
        eventually(lambda: send.call_count >= 2)
        eventually(lambda: not app.get_health()["output_errors"])
        assert [call.args[0].title for call in send.call_args_list] == ["A", "B"]


def test_manual_refresh_republishes_unchanged_frame(tmp_path, source):
    screen = Screen()
    app = build(tmp_path, source, [screen])
    with running(app, threading.Event()):
        eventually(lambda: screen.frames)
        app.request_artwork_refresh()
        eventually(lambda: len(screen.frames) == 2)


def test_failed_enricher_does_not_leak_partial_changes(tmp_path, source):
    def broken(item):
        item.images.clear()
        item.ids["bad"] = "value"
        raise RuntimeError("no response")

    def following(item):
        item.summary = "clean" if item.images and not item.ids else "dirty"

    app = build(
        tmp_path, source, [], [SimpleNamespace(enrich=broken), SimpleNamespace(enrich=following)]
    )
    item = source.get_now_playing()
    app._artwork.enrich_item(item)
    assert item.summary == "clean"

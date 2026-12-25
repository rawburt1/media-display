"""Tests for MediaDataStore - a unified artwork/lyrics/metadata cache,
wired into the live app for album art, movie/series posters+fanart, and
lyrics - see the module's own docstring."""

import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest

from mediainfo.cache import ImageCache
from mediainfo.config import MediaDataConfig, MediaDataRefreshConfig
from mediainfo.stores.media_data_store import MediaDataStore


def _store(
    tmp_path,
    refresh=None,
    cache=None,
    discogs_token="",
    tmdb_api_key="",
    fanarttv_api_key="",
    lastfm_api_key="",
    **kwargs,
):
    return MediaDataStore(
        MediaDataConfig(path=str(tmp_path), refresh=refresh or MediaDataRefreshConfig(), **kwargs),
        cache=cache,
        discogs_token=discogs_token,
        tmdb_api_key=tmdb_api_key,
        fanarttv_api_key=fanarttv_api_key,
        lastfm_api_key=lastfm_api_key,
    )


def _wait_for_background_refresh(store, timeout=2.0):
    """Block until every in-flight _background_refresh() thread started
    by `store` has finished (see MediaDataStore._in_flight) -
    used by tests that need to observe a stale-refresh's result, since
    it's no longer applied synchronously before _resolve_artwork returns."""
    deadline = time.monotonic() + timeout
    while store._in_flight:
        if time.monotonic() > deadline:
            raise AssertionError("background refresh did not finish in time")
        time.sleep(0.005)


# ---------------------------------------------------------------------------
# Path builders
# ---------------------------------------------------------------------------


def test_movie_dir_includes_year(tmp_path):
    store = _store(tmp_path)
    assert store.movie_dir("Alien", 1979) == tmp_path / "movies" / "Alien (1979)"


def test_series_dir_includes_year(tmp_path):
    store = _store(tmp_path)
    assert store.series_dir("Zero Day", 2025) == tmp_path / "series" / "Zero Day (2025)"


def test_album_dir_includes_artist_and_year(tmp_path):
    store = _store(tmp_path)
    expected = tmp_path / "music" / "Led Zeppelin" / "Houses of the Holy (1973)"
    assert store.album_dir("Led Zeppelin", "Houses of the Holy", 1973) == expected


def test_artist_dir_is_the_album_dirs_parent(tmp_path):
    store = _store(tmp_path)
    assert store.artist_dir("Led Zeppelin") == tmp_path / "music" / "Led Zeppelin"
    assert store.album_dir("Led Zeppelin", "Houses of the Holy", 1973).parent == store.artist_dir(
        "Led Zeppelin"
    )


def test_movie_dir_omits_parens_when_year_missing(tmp_path):
    store = _store(tmp_path)
    assert store.movie_dir("Alien", None) == tmp_path / "movies" / "Alien"


def test_series_dir_omits_parens_when_year_missing(tmp_path):
    store = _store(tmp_path)
    assert store.series_dir("Zero Day", None) == tmp_path / "series" / "Zero Day"


def test_album_dir_omits_parens_when_year_missing(tmp_path):
    store = _store(tmp_path)
    expected = tmp_path / "music" / "Led Zeppelin" / "Houses of the Holy"
    assert store.album_dir("Led Zeppelin", "Houses of the Holy", None) == expected


def test_special_characters_in_title_are_sanitized(tmp_path):
    store = _store(tmp_path)
    path = store.movie_dir("Ocean's 8: A/V Cut", 2018)
    assert "/" not in path.name
    assert ":" not in path.name


def test_special_characters_in_artist_and_album_are_sanitized(tmp_path):
    store = _store(tmp_path)
    path = store.album_dir("AC/DC", "High Voltage", 1976)
    assert "/" not in path.parent.name  # the artist segment
    assert path.parent.name != ""


def test_different_special_character_titles_do_not_collide(tmp_path):
    store = _store(tmp_path)
    a = store.movie_dir("Ke$ha: Behind the Music", 2010)
    b = store.movie_dir("Ke_ha: Behind the Music", 2010)
    assert a != b


def test_movie_dir_is_rooted_under_configured_path(tmp_path):
    store = _store(tmp_path)
    assert store.root == tmp_path.resolve()
    assert str(store.movie_dir("Alien", 1979)).startswith(str(tmp_path.resolve()))


# ---------------------------------------------------------------------------
# Config wiring
# ---------------------------------------------------------------------------


def test_config_from_dict_defaults():
    from mediainfo.config import Config

    config = Config.from_dict({})
    assert config.mediadata.path == "./mediadata"
    assert config.mediadata.cache_first is True
    assert config.mediadata.refresh.enabled is True
    assert config.mediadata.refresh.movies_days == 180
    assert config.mediadata.refresh.series_days == 30
    assert config.mediadata.refresh.music_days == 365


def test_config_from_dict_honors_overrides():
    from mediainfo.config import Config

    config = Config.from_dict(
        {
            "mediadata": {
                "path": "/data/mediadata",
                "cache_first": False,
                "refresh": {
                    "enabled": False,
                    "movies_days": 30,
                    "series_days": 7,
                    "music_days": 90,
                },
            }
        }
    )
    assert config.mediadata.path == "/data/mediadata"
    assert config.mediadata.cache_first is False
    assert config.mediadata.refresh.enabled is False
    assert config.mediadata.refresh.movies_days == 30
    assert config.mediadata.refresh.series_days == 7
    assert config.mediadata.refresh.music_days == 90


def test_config_from_dict_partial_refresh_override_keeps_other_defaults():
    from mediainfo.config import Config

    config = Config.from_dict({"mediadata": {"refresh": {"movies_days": 60}}})
    assert config.mediadata.refresh.movies_days == 60
    assert config.mediadata.refresh.series_days == 30  # untouched default
    assert config.mediadata.refresh.enabled is True


# ---------------------------------------------------------------------------
# metadata.json read/write
# ---------------------------------------------------------------------------


def test_read_metadata_returns_empty_dict_when_missing(tmp_path):
    store = _store(tmp_path)
    item_dir = store.movie_dir("Alien", 1979)
    assert store._read_metadata(item_dir) == {}


def test_write_then_read_metadata_round_trips(tmp_path):
    store = _store(tmp_path)
    item_dir = store.movie_dir("Alien", 1979)
    data = {"title": "Alien", "year": 1979, "media_type": "movie", "external_ids": {"tmdb": "348"}}

    store._write_metadata(item_dir, data)

    assert store._read_metadata(item_dir) == data


def test_write_metadata_creates_item_directory(tmp_path):
    store = _store(tmp_path)
    item_dir = store.movie_dir("Alien", 1979)
    assert not item_dir.exists()

    store._write_metadata(item_dir, {"title": "Alien"})

    assert item_dir.exists()
    assert (item_dir / "metadata.json").exists()


def test_write_metadata_does_not_leave_a_tmp_file_behind(tmp_path):
    store = _store(tmp_path)
    item_dir = store.movie_dir("Alien", 1979)

    store._write_metadata(item_dir, {"title": "Alien"})

    assert not (item_dir / "metadata.json.tmp").exists()


def test_read_metadata_returns_empty_dict_for_corrupt_json(tmp_path):
    store = _store(tmp_path)
    item_dir = store.movie_dir("Alien", 1979)
    item_dir.mkdir(parents=True)
    (item_dir / "metadata.json").write_text("not valid json{{{", encoding="utf-8")

    assert store._read_metadata(item_dir) == {}


def test_write_metadata_overwrites_previous_content(tmp_path):
    store = _store(tmp_path)
    item_dir = store.movie_dir("Alien", 1979)

    store._write_metadata(item_dir, {"title": "Alien", "year": 1979})
    store._write_metadata(
        item_dir, {"title": "Alien", "year": 1979, "external_ids": {"tmdb": "348"}}
    )

    assert store._read_metadata(item_dir) == {
        "title": "Alien",
        "year": 1979,
        "external_ids": {"tmdb": "348"},
    }


# ---------------------------------------------------------------------------
# _resolve_artwork: cache-first + refresh-policy core
# ---------------------------------------------------------------------------


def _seed_stale_entry(store, item_dir, filename, metadata_key, days_old, content=b"old-bytes"):
    """Write an existing artwork file plus a metadata.json entry whose
    last_checked is `days_old` days in the past."""
    path = item_dir / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    old_ts = (datetime.now(timezone.utc) - timedelta(days=days_old)).isoformat()
    store._write_metadata(
        item_dir,
        {
            "artwork": {
                metadata_key: {
                    "path": filename,
                    "source": "tmdb",
                    "last_checked": old_ts,
                    "last_updated": old_ts,
                }
            },
        },
    )


def test_resolve_artwork_fetches_when_missing(tmp_path):
    store = _store(tmp_path)
    item_dir = store.movie_dir("Alien", 1979)
    fetch_fn = MagicMock(return_value=(b"new-bytes", "tmdb"))

    result = store._resolve_artwork(item_dir, "poster.jpg", "poster", 180, fetch_fn)

    fetch_fn.assert_called_once()
    assert result == item_dir / "poster.jpg"
    assert result.read_bytes() == b"new-bytes"
    metadata = store._read_metadata(item_dir)
    entry = metadata["artwork"]["poster"]
    assert entry["source"] == "tmdb"
    assert entry["last_checked"] == entry["last_updated"]


def test_resolve_artwork_returns_none_when_missing_and_fetch_finds_nothing(tmp_path):
    store = _store(tmp_path)
    item_dir = store.movie_dir("Alien", 1979)
    fetch_fn = MagicMock(return_value=None)

    result = store._resolve_artwork(item_dir, "poster.jpg", "poster", 180, fetch_fn)

    assert result is None
    assert not (item_dir / "poster.jpg").exists()


def test_resolve_artwork_uses_cache_without_fetching_when_fresh(tmp_path):
    store = _store(tmp_path)
    item_dir = store.movie_dir("Alien", 1979)
    _seed_stale_entry(store, item_dir, "poster.jpg", "poster", days_old=1)
    fetch_fn = MagicMock()

    result = store._resolve_artwork(item_dir, "poster.jpg", "poster", 180, fetch_fn)

    fetch_fn.assert_not_called()
    assert result == item_dir / "poster.jpg"
    assert result.read_bytes() == b"old-bytes"


def test_resolve_artwork_refreshes_when_stale(tmp_path):
    store = _store(tmp_path)
    item_dir = store.movie_dir("Alien", 1979)
    _seed_stale_entry(store, item_dir, "poster.jpg", "poster", days_old=200)
    fetch_fn = MagicMock(return_value=(b"refreshed-bytes", "tmdb"))

    result = store._resolve_artwork(item_dir, "poster.jpg", "poster", 180, fetch_fn)
    _wait_for_background_refresh(store)

    fetch_fn.assert_called_once()
    assert result.read_bytes() == b"refreshed-bytes"
    entry = store._read_metadata(item_dir)["artwork"]["poster"]
    assert entry["last_checked"] == entry["last_updated"]


def test_resolve_artwork_keeps_old_file_when_refresh_fetch_fails(tmp_path):
    store = _store(tmp_path)
    item_dir = store.movie_dir("Alien", 1979)
    _seed_stale_entry(store, item_dir, "poster.jpg", "poster", days_old=200)
    fetch_fn = MagicMock(return_value=None)

    result = store._resolve_artwork(item_dir, "poster.jpg", "poster", 180, fetch_fn)
    _wait_for_background_refresh(store)

    fetch_fn.assert_called_once()
    assert result.read_bytes() == b"old-bytes"  # unchanged


def test_resolve_artwork_bumps_last_checked_but_not_last_updated_when_fetch_fails(tmp_path):
    store = _store(tmp_path)
    item_dir = store.movie_dir("Alien", 1979)
    _seed_stale_entry(store, item_dir, "poster.jpg", "poster", days_old=200)
    old_entry = store._read_metadata(item_dir)["artwork"]["poster"]
    fetch_fn = MagicMock(return_value=None)

    store._resolve_artwork(item_dir, "poster.jpg", "poster", 180, fetch_fn)
    _wait_for_background_refresh(store)

    new_entry = store._read_metadata(item_dir)["artwork"]["poster"]
    assert new_entry["last_checked"] != old_entry["last_checked"]
    assert new_entry["last_updated"] == old_entry["last_updated"]


def test_resolve_artwork_bumps_both_timestamps_when_fetch_succeeds(tmp_path):
    store = _store(tmp_path)
    item_dir = store.movie_dir("Alien", 1979)
    _seed_stale_entry(store, item_dir, "poster.jpg", "poster", days_old=200)
    old_entry = store._read_metadata(item_dir)["artwork"]["poster"]
    fetch_fn = MagicMock(return_value=(b"new-bytes", "tmdb"))

    store._resolve_artwork(item_dir, "poster.jpg", "poster", 180, fetch_fn)
    _wait_for_background_refresh(store)

    new_entry = store._read_metadata(item_dir)["artwork"]["poster"]
    assert new_entry["last_checked"] != old_entry["last_checked"]
    assert new_entry["last_updated"] != old_entry["last_updated"]


def test_resolve_artwork_stale_refresh_does_not_block_the_caller(tmp_path):
    """The whole point of backgrounding the stale-refresh fetch: a slow
    fetch_fn must not delay _resolve_artwork's return."""
    store = _store(tmp_path)
    item_dir = store.movie_dir("Alien", 1979)
    _seed_stale_entry(store, item_dir, "poster.jpg", "poster", days_old=200)
    release_fetch = threading.Event()

    def slow_fetch():
        release_fetch.wait(timeout=2.0)
        return (b"refreshed-bytes", "tmdb")

    start = time.monotonic()
    result = store._resolve_artwork(item_dir, "poster.jpg", "poster", 180, slow_fetch)
    elapsed = time.monotonic() - start

    assert elapsed < 0.5  # returned long before slow_fetch's own wait finishes
    assert result.read_bytes() == b"old-bytes"  # not yet refreshed

    release_fetch.set()
    _wait_for_background_refresh(store)
    assert result.read_bytes() == b"refreshed-bytes"


def test_resolve_artwork_stale_refresh_is_not_duplicated_while_in_flight(tmp_path):
    store = _store(tmp_path)
    item_dir = store.movie_dir("Alien", 1979)
    _seed_stale_entry(store, item_dir, "poster.jpg", "poster", days_old=200)
    release_fetch = threading.Event()
    call_count = 0

    def slow_fetch():
        nonlocal call_count
        call_count += 1
        release_fetch.wait(timeout=2.0)
        return (b"refreshed-bytes", "tmdb")

    store._resolve_artwork(item_dir, "poster.jpg", "poster", 180, slow_fetch)
    # Second call while the first refresh is still in flight - must not
    # start a duplicate background fetch for the same file.
    store._resolve_artwork(item_dir, "poster.jpg", "poster", 180, slow_fetch)

    release_fetch.set()
    _wait_for_background_refresh(store)
    assert call_count == 1


def test_resolve_artwork_stale_refresh_exception_is_logged_not_raised(tmp_path):
    store = _store(tmp_path)
    item_dir = store.movie_dir("Alien", 1979)
    _seed_stale_entry(store, item_dir, "poster.jpg", "poster", days_old=200)

    def failing_fetch():
        raise RuntimeError("boom")

    result = store._resolve_artwork(item_dir, "poster.jpg", "poster", 180, failing_fetch)
    _wait_for_background_refresh(store)  # must not raise, and must finish

    assert result.read_bytes() == b"old-bytes"  # unchanged, no crash


def test_resolve_artwork_does_not_refresh_when_refresh_disabled(tmp_path):
    store = _store(tmp_path, refresh=MediaDataRefreshConfig(enabled=False))
    item_dir = store.movie_dir("Alien", 1979)
    _seed_stale_entry(store, item_dir, "poster.jpg", "poster", days_old=200)
    fetch_fn = MagicMock()

    result = store._resolve_artwork(item_dir, "poster.jpg", "poster", 180, fetch_fn)

    fetch_fn.assert_not_called()
    assert result.read_bytes() == b"old-bytes"


def test_resolve_artwork_still_fetches_when_missing_even_if_refresh_disabled(tmp_path):
    store = _store(tmp_path, refresh=MediaDataRefreshConfig(enabled=False))
    item_dir = store.movie_dir("Alien", 1979)
    fetch_fn = MagicMock(return_value=(b"new-bytes", "tmdb"))

    result = store._resolve_artwork(item_dir, "poster.jpg", "poster", 180, fetch_fn)

    fetch_fn.assert_called_once()
    assert result.read_bytes() == b"new-bytes"


def test_resolve_artwork_with_max_age_none_never_refetches_once_present(tmp_path):
    """max_age_days=None is the lyrics case: never stale by age."""
    store = _store(tmp_path)
    item_dir = store.movie_dir("Alien", 1979)
    _seed_stale_entry(store, item_dir, "lyrics.lrc", "lyrics", days_old=10_000)
    fetch_fn = MagicMock()

    result = store._resolve_artwork(item_dir, "lyrics.lrc", "lyrics", None, fetch_fn)

    fetch_fn.assert_not_called()
    assert result.read_bytes() == b"old-bytes"


# ---------------------------------------------------------------------------
# Concurrent fetches
# ---------------------------------------------------------------------------


class _BlockedFetch:
    """A fetch_fn that reports when it is called and then waits."""

    def __init__(self, result=(b"slow", "tmdb")):
        self.result = result
        self.calls = 0
        self.entered = threading.Event()
        self.release = threading.Event()

    def __call__(self):
        self.calls += 1
        self.entered.set()
        assert self.release.wait(5)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


@pytest.fixture
def pool():
    with ThreadPoolExecutor(4) as executor:
        yield executor


def _wait_until_waiting(future, count):
    """Until `count` callers are blocked on the in-flight fetch."""
    deadline = time.monotonic() + 3
    while len(future._condition._waiters) + len(future._waiters) < count:
        assert time.monotonic() < deadline
        time.sleep(0.005)


@pytest.mark.parametrize("force", [False, True])
def test_blocked_fetch_does_not_delay_another_album(tmp_path, pool, force):
    store = _store(tmp_path)
    slow_dir, local_dir = store.album_dir("A", "Slow", 2000), store.album_dir("B", "Local", 2001)
    if force:
        _seed_stale_entry(store, slow_dir, "albumart.jpg", "albumart", days_old=1)
    _seed_stale_entry(store, local_dir, "albumart.jpg", "albumart", days_old=1)
    slow = _BlockedFetch()
    first = pool.submit(
        store._resolve_artwork, slow_dir, "albumart.jpg", "albumart", 180, slow, force
    )
    try:
        assert slow.entered.wait(3)
        local = pool.submit(
            store._resolve_artwork, local_dir, "albumart.jpg", "albumart", 180, MagicMock()
        )
        assert local.result(timeout=2).read_bytes() == b"old-bytes"
        # Nor does it delay a first fetch for something else.
        other = pool.submit(
            store._resolve_artwork, local_dir, "back.jpg", "back", 180, lambda: (b"new", "x")
        )
        assert other.result(timeout=2).read_bytes() == b"new"
        if force:
            # The old picture stays available while it is being replaced.
            same = pool.submit(
                store._resolve_artwork, slow_dir, "albumart.jpg", "albumart", 180, MagicMock()
            )
            assert same.result(timeout=2).read_bytes() == b"old-bytes"
        assert not first.done()
    finally:
        slow.release.set()
    assert first.result(timeout=3).read_bytes() == b"slow"
    assert not store._in_flight


@pytest.mark.parametrize("result", [(b"slow", "tmdb"), None, RuntimeError("boom")])
def test_simultaneous_misses_share_one_fetch_and_a_later_call_retries(tmp_path, pool, result):
    store = _store(tmp_path)
    item_dir = store.movie_dir("Alien", 1979)
    path = item_dir / "poster.jpg"
    slow = _BlockedFetch(result)
    calls = [pool.submit(store._resolve_artwork, item_dir, "poster.jpg", "poster", 180, slow)]
    try:
        assert slow.entered.wait(3)
        calls += [
            pool.submit(store._resolve_artwork, item_dir, "poster.jpg", "poster", 180, slow)
            for _ in range(2)
        ]
        _wait_until_waiting(store._in_flight[path], 2)
    finally:
        slow.release.set()
    for call in calls:
        if isinstance(result, Exception):
            with pytest.raises(RuntimeError, match="boom"):
                call.result(timeout=3)
        else:
            assert call.result(timeout=3) == (path if result else None)
    assert slow.calls == 1
    assert not store._in_flight

    again = MagicMock(return_value=(b"second", "tmdb"))
    assert store._resolve_artwork(item_dir, "poster.jpg", "poster", 180, again) == path
    assert again.called is (result != (b"slow", "tmdb"))


def test_overlapping_fetches_in_one_directory_keep_both_entries(tmp_path, pool):
    store = _store(tmp_path)
    item_dir = store.album_dir("Artist", "Album", 2000)
    art, lyrics = _BlockedFetch((b"art", "musicbrainz")), _BlockedFetch((b"words", "lrclib"))
    first = pool.submit(store._resolve_artwork, item_dir, "albumart.jpg", "albumart", 180, art)
    second = pool.submit(store._resolve_track_lyrics, item_dir, "Song.lrc", "Song", lyrics)
    try:
        assert art.entered.wait(3) and lyrics.entered.wait(3)
    finally:
        art.release.set()
        lyrics.release.set()
    assert first.result(timeout=3).read_bytes() == b"art"
    assert second.result(timeout=3).read_bytes() == b"words"
    metadata = store._read_metadata(item_dir)
    assert metadata["artwork"]["albumart"]["source"] == "musicbrainz"
    assert metadata["tracks"]["Song"]["lyrics"]["source"] == "lrclib"


def test_forced_refresh_during_a_background_refresh_fetches_again_and_wins(tmp_path, pool):
    store = _store(tmp_path)
    item_dir = store.movie_dir("Alien", 1979)
    path = item_dir / "poster.jpg"
    _seed_stale_entry(store, item_dir, "poster.jpg", "poster", days_old=200)
    background = _BlockedFetch((b"background", "tmdb"))
    store._resolve_artwork(item_dir, "poster.jpg", "poster", 180, background)
    forced_fetch = MagicMock(return_value=(b"forced", "tmdb"))
    try:
        assert background.entered.wait(3)
        forced = pool.submit(
            store._resolve_artwork, item_dir, "poster.jpg", "poster", 180, forced_fetch, True
        )
        _wait_until_waiting(store._in_flight[path], 1)
        forced_fetch.assert_not_called()
    finally:
        background.release.set()
    assert forced.result(timeout=3) == path
    forced_fetch.assert_called_once()
    assert path.read_bytes() == b"forced"
    assert not store._in_flight


def test_refresh_can_be_retried_when_its_thread_could_not_start(tmp_path):
    store = _store(tmp_path)
    item_dir = store.movie_dir("Alien", 1979)
    _seed_stale_entry(store, item_dir, "poster.jpg", "poster", days_old=200)
    with patch("threading.Thread.start", side_effect=RuntimeError("no threads")):
        with pytest.raises(RuntimeError, match="no threads"):
            store._resolve_artwork(item_dir, "poster.jpg", "poster", 180, MagicMock())
    fetch = MagicMock(return_value=(b"new", "tmdb"))
    path = store._resolve_artwork(item_dir, "poster.jpg", "poster", 180, fetch)
    _wait_for_background_refresh(store)
    assert path.read_bytes() == b"new"


# ---------------------------------------------------------------------------
# Movies
# ---------------------------------------------------------------------------


def test_get_movie_poster_fetches_when_missing(tmp_path):
    store = _store(tmp_path)
    with patch.object(
        store, "_fetch_movie_artwork", return_value=(b"poster-bytes", "tmdb")
    ) as fetch:
        result = store.get_movie_poster("Alien", 1979)

    assert result == store.movie_dir("Alien", 1979) / "poster.jpg"
    assert result.read_bytes() == b"poster-bytes"
    fetch.assert_called_once_with("Alien", 1979, "poster")


def test_get_movie_fanart_uses_a_separate_file_from_poster(tmp_path):
    store = _store(tmp_path)
    with patch.object(store, "_fetch_movie_artwork", return_value=(b"fanart-bytes", "tmdb")):
        result = store.get_movie_fanart("Alien", 1979)

    assert result == store.movie_dir("Alien", 1979) / "fanart.jpg"


def test_fetch_movie_artwork_no_tmdb_key_returns_none(tmp_path):
    store = _store(tmp_path)  # no tmdb_api_key configured
    with patch("mediainfo.stores.media_data_store.tmdb.find_movie") as find_movie:
        result = store._fetch_movie_artwork("Alien", 1979, "poster")

    find_movie.assert_not_called()
    assert result is None


def test_refresh_movie_forces_fetch_even_when_fresh(tmp_path):
    store = _store(tmp_path)
    item_dir = store.movie_dir("Alien", 1979)
    _seed_stale_entry(store, item_dir, "poster.jpg", "poster", days_old=1)
    _seed_stale_entry(store, item_dir, "fanart.jpg", "fanart", days_old=1)

    with patch.object(
        store,
        "_fetch_movie_artwork",
        return_value=(b"refreshed", "tmdb"),
    ) as fetch:
        updated = store.refresh_movie("Alien", 1979)

    assert fetch.call_count == 2  # poster + fanart, despite both being fresh
    assert updated is True
    assert (item_dir / "poster.jpg").read_bytes() == b"refreshed"


def test_refresh_movie_returns_false_when_no_tmdb_key_configured(tmp_path):
    store = _store(tmp_path)  # no tmdb_api_key - _fetch_movie_artwork finds nothing
    updated = store.refresh_movie("Alien", 1979)
    assert updated is False


# ---------------------------------------------------------------------------
# Series
# ---------------------------------------------------------------------------


def test_get_series_poster_fetches_when_missing(tmp_path):
    store = _store(tmp_path)
    with patch.object(
        store, "_fetch_series_artwork", return_value=(b"poster-bytes", "tvdb")
    ) as fetch:
        result = store.get_series_poster("Zero Day", 2025)

    assert result == store.series_dir("Zero Day", 2025) / "poster.jpg"
    fetch.assert_called_once_with("Zero Day", 2025, "poster")


def test_refresh_series_forces_fetch_even_when_fresh(tmp_path):
    store = _store(tmp_path)
    item_dir = store.series_dir("Zero Day", 2025)
    _seed_stale_entry(store, item_dir, "poster.jpg", "poster", days_old=1)
    _seed_stale_entry(store, item_dir, "fanart.jpg", "fanart", days_old=1)

    with patch.object(store, "_fetch_series_artwork", return_value=(b"refreshed", "tvdb")) as fetch:
        updated = store.refresh_series("Zero Day", 2025)

    assert fetch.call_count == 2
    assert updated is True


def test_series_uses_series_days_refresh_policy_not_movies(tmp_path):
    """Series refreshes more often (30d default) than movies (180d) -
    confirm get_series_poster checks staleness against series_days."""
    store = _store(tmp_path)
    item_dir = store.series_dir("Zero Day", 2025)
    _seed_stale_entry(
        store, item_dir, "poster.jpg", "poster", days_old=45
    )  # stale for series, not movies

    with patch.object(store, "_fetch_series_artwork", return_value=(b"new", "tvdb")) as fetch:
        store.get_series_poster("Zero Day", 2025)

    fetch.assert_called_once()  # would NOT have refetched at the movies_days=180 policy


# ---------------------------------------------------------------------------
# Music
# ---------------------------------------------------------------------------


def test_get_album_art_fetches_when_missing(tmp_path):
    store = _store(tmp_path)
    with patch.object(
        store,
        "_fetch_album_artwork",
        return_value=(b"art-bytes", "musicbrainz"),
    ) as fetch:
        result = store.get_album_art("Led Zeppelin", "Houses of the Holy", 1973)

    assert result == store.album_dir("Led Zeppelin", "Houses of the Holy", 1973) / "albumart.jpg"
    fetch.assert_called_once_with("Led Zeppelin", "Houses of the Holy", 1973, "albumart")


def test_refresh_album_forces_fetch_even_when_fresh(tmp_path):
    store = _store(tmp_path)
    item_dir = store.album_dir("Led Zeppelin", "Houses of the Holy", 1973)
    _seed_stale_entry(store, item_dir, "albumart.jpg", "albumart", days_old=1)
    _seed_stale_entry(store, item_dir, "fanart.jpg", "fanart", days_old=1)

    with patch.object(
        store, "_fetch_album_artwork", return_value=(b"refreshed", "fanarttv")
    ) as fetch:
        updated = store.refresh_album("Led Zeppelin", "Houses of the Holy", 1973)

    assert fetch.call_count == 2
    assert updated is True


def test_album_uses_music_days_refresh_policy(tmp_path):
    store = _store(tmp_path)
    item_dir = store.album_dir("Led Zeppelin", "Houses of the Holy", 1973)
    # Stale for movies (180d)/series (30d) but not for music (365d default).
    _seed_stale_entry(store, item_dir, "albumart.jpg", "albumart", days_old=200)

    with patch.object(store, "_fetch_album_artwork") as fetch:
        store.get_album_art("Led Zeppelin", "Houses of the Holy", 1973)

    fetch.assert_not_called()  # still fresh under the 365-day music policy


# ---------------------------------------------------------------------------
# Artist photo
# ---------------------------------------------------------------------------


def test_get_artist_photo_fetches_when_missing(tmp_path):
    store = _store(tmp_path)
    with patch.object(
        store,
        "_fetch_artist_photo",
        return_value=(b"photo-bytes", "wikipedia"),
    ) as fetch:
        result = store.get_artist_photo("Led Zeppelin")

    assert result == store.artist_dir("Led Zeppelin") / "artist.jpg"
    fetch.assert_called_once_with("Led Zeppelin")


def test_refresh_artist_photo_forces_fetch_even_when_fresh(tmp_path):
    store = _store(tmp_path)
    item_dir = store.artist_dir("Led Zeppelin")
    _seed_stale_entry(store, item_dir, "artist.jpg", "artist_photo", days_old=1)

    with patch.object(store, "_fetch_artist_photo", return_value=(b"refreshed", "lastfm")) as fetch:
        updated = store.refresh_artist_photo("Led Zeppelin")

    fetch.assert_called_once_with("Led Zeppelin")
    assert updated is True


def test_artist_photo_uses_music_days_refresh_policy(tmp_path):
    store = _store(tmp_path)
    item_dir = store.artist_dir("Led Zeppelin")
    # Stale for movies (180d)/series (30d) but not for music (365d default).
    _seed_stale_entry(store, item_dir, "artist.jpg", "artist_photo", days_old=200)

    with patch.object(store, "_fetch_artist_photo") as fetch:
        store.get_artist_photo("Led Zeppelin")

    fetch.assert_not_called()  # still fresh under the 365-day music policy


# ---------------------------------------------------------------------------
# Real _fetch_artist_photo implementation (mocking the underlying
# Wikipedia/Last.fm HTTP calls, never a real network request - see
# test_wikipedia.py/test_lastfm.py for the equivalent enricher-level tests
# of the same underlying functions).
# ---------------------------------------------------------------------------


@patch("mediainfo.enrichers.wikipedia.requests.get")
def test_fetch_artist_photo_via_wikipedia(mock_get, tmp_path):
    search_response = MagicMock(
        json=lambda: {"query": {"search": [{"title": "Led Zeppelin"}]}},
        raise_for_status=MagicMock(),
    )
    summary_response = MagicMock(
        status_code=200,
        json=lambda: {
            "extract": "An English rock band.",
            "originalimage": {"source": "https://example.com/original.jpg"},
        },
        raise_for_status=MagicMock(),
    )
    mock_get.side_effect = [search_response, summary_response]

    cache = ImageCache(tmp_path / "cache")
    with patch.object(cache, "download_temp", return_value=None) as download_temp:
        store = _store(tmp_path / "store", cache=cache)
        result = store._fetch_artist_photo("Led Zeppelin")

    download_temp.assert_called_once()
    assert download_temp.call_args.args[0].url == "https://example.com/original.jpg"
    assert result is None  # download_temp returning None -> no bytes to write


@patch("mediainfo.enrichers.lastfm.requests.get")
@patch("mediainfo.enrichers.wikipedia.requests.get")
def test_fetch_artist_photo_falls_back_to_lastfm(mock_wiki_get, mock_lastfm_get, tmp_path):
    mock_wiki_get.return_value = MagicMock(
        json=lambda: {"query": {"search": []}},
        raise_for_status=MagicMock(),
    )  # Wikipedia finds nothing
    mock_lastfm_get.return_value = MagicMock(
        json=lambda: {
            "artist": {"image": [{"size": "mega", "#text": "https://lastfm.example/x.jpg"}]}
        },
        raise_for_status=MagicMock(),
    )

    cache = ImageCache(tmp_path / "cache")
    with patch.object(cache, "download_temp", return_value=None) as download_temp:
        store = _store(tmp_path / "store", cache=cache, lastfm_api_key="test-key")
        store._fetch_artist_photo("Led Zeppelin")

    assert download_temp.call_args.args[0].url == "https://lastfm.example/x.jpg"


@patch("mediainfo.enrichers.wikipedia.requests.get")
def test_fetch_artist_photo_no_lastfm_key_skips_fallback(mock_get, tmp_path):
    mock_get.return_value = MagicMock(
        json=lambda: {"query": {"search": []}},
        raise_for_status=MagicMock(),
    )

    store = _store(tmp_path, lastfm_api_key="")  # blank - Last.fm never even attempted
    with patch("mediainfo.stores.media_data_store.lastfm.fetch_artist_image") as fetch_artist_image:
        result = store._fetch_artist_photo("Led Zeppelin")

    fetch_artist_image.assert_not_called()
    assert result is None


def test_fetch_artist_photo_without_cache_configured_returns_none(tmp_path):
    store = _store(tmp_path)  # no cache= passed
    with patch(
        "mediainfo.stores.media_data_store.wikipedia.lookup",
        return_value=("bio", "https://example.com/x.jpg"),
    ):
        result = store._fetch_artist_photo("Led Zeppelin")

    assert result is None


def test_fetch_artist_photo_downloads_real_bytes(tmp_path):
    store = _store(tmp_path / "store", cache=ImageCache(tmp_path / "cache"))
    downloaded = tmp_path / "downloaded.jpg"
    downloaded.write_bytes(b"real-photo-bytes")

    with (
        patch(
            "mediainfo.stores.media_data_store.wikipedia.lookup",
            return_value=("bio", "https://example.com/x.jpg"),
        ),
        patch.object(store._cache, "download_temp", return_value=downloaded),
    ):
        result = store._fetch_artist_photo("Led Zeppelin")

    assert result == (b"real-photo-bytes", "wikipedia")
    assert not downloaded.exists()  # temp file cleaned up after reading


# ---------------------------------------------------------------------------
# Real _fetch_album_artwork / _fetch_lyrics implementations (mocking the
# underlying MusicBrainz/Discogs/LRCLIB HTTP calls, never a real network
# request - see test_musicbrainz.py/test_discogs.py/test_lrclib.py for the
# equivalent enricher-level tests of the same underlying functions).
# ---------------------------------------------------------------------------


@patch("mediainfo.enrichers.musicbrainz.requests.head")
@patch("mediainfo.enrichers.musicbrainz.requests.get")
def test_fetch_album_artwork_via_musicbrainz(mock_get, mock_head, tmp_path):
    mock_get.return_value.json.return_value = {
        "release-groups": [
            {
                "id": "rg-1",
                "primary-type": "Album",
                "artist-credit": [{"artist": {"id": "artist-1"}}],
            }
        ]
    }
    mock_head.return_value.status_code = 200
    mock_head.return_value.url = "https://coverartarchive.org/release-group/rg-1/front-500.jpg"

    cache = ImageCache(tmp_path / "cache")
    with patch.object(cache, "download_temp", return_value=None) as download_temp:
        store = _store(tmp_path / "store", cache=cache)
        result = store._fetch_album_artwork("Led Zeppelin", "Houses of the Holy", 1973, "albumart")

    download_temp.assert_called_once()
    assert (
        download_temp.call_args.args[0].url
        == "https://coverartarchive.org/release-group/rg-1/front-500.jpg"
    )
    assert result is None  # download_temp returning None -> no bytes to write


@patch("mediainfo.enrichers.discogs.requests.get")
@patch("mediainfo.enrichers.musicbrainz.requests.head")
@patch("mediainfo.enrichers.musicbrainz.requests.get")
def test_fetch_album_artwork_falls_back_to_discogs(
    mock_mb_get, mock_mb_head, mock_discogs_get, tmp_path
):
    mock_mb_get.return_value.json.return_value = {"release-groups": []}  # MusicBrainz finds nothing
    mock_discogs_get.return_value.json.return_value = {
        "results": [{"cover_image": "https://discogs.example/cover.jpg"}]
    }

    cache = ImageCache(tmp_path / "cache")
    with patch.object(cache, "download_temp", return_value=None) as download_temp:
        store = _store(tmp_path / "store", cache=cache, discogs_token="test-token")
        store._fetch_album_artwork("Led Zeppelin", "Houses of the Holy", 1973, "albumart")

    assert download_temp.call_args.args[0].url == "https://discogs.example/cover.jpg"


@patch("mediainfo.enrichers.musicbrainz.requests.head")
@patch("mediainfo.enrichers.musicbrainz.requests.get")
def test_fetch_album_artwork_no_discogs_token_skips_fallback(mock_get, mock_head, tmp_path):
    mock_get.return_value.json.return_value = {"release-groups": []}

    store = _store(tmp_path, discogs_token="")  # blank - Discogs never even attempted
    with patch("mediainfo.stores.media_data_store.discogs.find_cover") as find_cover:
        result = store._fetch_album_artwork("Led Zeppelin", "Houses of the Holy", 1973, "albumart")

    find_cover.assert_not_called()
    assert result is None


def test_fetch_album_artwork_fanart_kind_is_never_fetched(tmp_path):
    store = _store(tmp_path, discogs_token="test-token")
    with patch(
        "mediainfo.stores.media_data_store.musicbrainz.resolve_release_group_ids"
    ) as resolve:
        result = store._fetch_album_artwork("Led Zeppelin", "Houses of the Holy", 1973, "fanart")

    resolve.assert_not_called()  # no source even attempted for "fanart"
    assert result is None


def test_fetch_album_artwork_without_cache_configured_returns_none(tmp_path):
    store = _store(tmp_path)  # no cache= passed
    with (
        patch(
            "mediainfo.stores.media_data_store.musicbrainz.resolve_release_group_ids",
            return_value=("a", "rg-1"),
        ),
        patch(
            "mediainfo.stores.media_data_store.musicbrainz.fetch_front_cover",
            return_value="https://example.com/x.jpg",
        ),
    ):
        result = store._fetch_album_artwork("Led Zeppelin", "Houses of the Holy", 1973, "albumart")

    assert result is None


def test_fetch_album_artwork_downloads_real_bytes(tmp_path):
    store = _store(tmp_path / "store", cache=ImageCache(tmp_path / "cache"))
    downloaded = tmp_path / "downloaded.jpg"
    downloaded.write_bytes(b"fake-jpeg-bytes")

    with (
        patch(
            "mediainfo.stores.media_data_store.musicbrainz.resolve_release_group_ids",
            return_value=("a", "rg-1"),
        ),
        patch(
            "mediainfo.stores.media_data_store.musicbrainz.fetch_front_cover",
            return_value="https://example.com/x.jpg",
        ),
        patch.object(ImageCache, "download_temp", return_value=downloaded),
    ):
        result = store._fetch_album_artwork("Led Zeppelin", "Houses of the Holy", 1973, "albumart")

    assert result == (b"fake-jpeg-bytes", "musicbrainz")
    assert not downloaded.exists()  # temp file cleaned up after reading


# ---------------------------------------------------------------------------
# Real _fetch_movie_artwork / _fetch_series_artwork implementations (mocking
# tmdb.find_movie/find_tv and fanarttv.fetch/best_url directly, rather than
# the raw HTTP calls - see test_tmdb.py/test_fanarttv.py for coverage of
# those functions themselves).
# ---------------------------------------------------------------------------


def test_fetch_movie_artwork_via_tmdb(tmp_path):
    store = _store(tmp_path, cache=ImageCache(tmp_path / "cache"), tmdb_api_key="tmdb-key")
    movie = {"id": 603, "poster_path": "/poster.jpg", "backdrop_path": "/backdrop.jpg"}

    with (
        patch(
            "mediainfo.stores.media_data_store.tmdb.find_movie", return_value=movie
        ) as find_movie,
        patch.object(ImageCache, "download_temp", return_value=None) as download_temp,
    ):
        result = store._fetch_movie_artwork("The Matrix", 1999, "poster")

    find_movie.assert_called_once_with("tmdb-key", "The Matrix", 1999)
    assert download_temp.call_args.args[0].url == "https://image.tmdb.org/t/p/w500/poster.jpg"
    assert result is None  # download_temp returning None -> no bytes to write


def test_fetch_movie_fanart_via_tmdb_uses_backdrop(tmp_path):
    store = _store(tmp_path, cache=ImageCache(tmp_path / "cache"), tmdb_api_key="tmdb-key")
    movie = {"id": 603, "poster_path": "/poster.jpg", "backdrop_path": "/backdrop.jpg"}

    with (
        patch("mediainfo.stores.media_data_store.tmdb.find_movie", return_value=movie),
        patch.object(ImageCache, "download_temp", return_value=None) as download_temp,
    ):
        store._fetch_movie_artwork("The Matrix", 1999, "fanart")

    assert download_temp.call_args.args[0].url == "https://image.tmdb.org/t/p/w1280/backdrop.jpg"


def test_movie_poster_and_fanart_share_one_tmdb_search(tmp_path):
    """get_movie_poster()+get_movie_fanart() called back-to-back for the
    same title (as MediaDataArtworkEnricher._enrich_media does) must not
    repeat the identical TMDb search - see _cached_lookup."""
    store = _store(tmp_path, cache=ImageCache(tmp_path / "cache"), tmdb_api_key="tmdb-key")
    movie = {"id": 603, "poster_path": "/poster.jpg", "backdrop_path": "/backdrop.jpg"}

    with (
        patch(
            "mediainfo.stores.media_data_store.tmdb.find_movie", return_value=movie
        ) as find_movie,
        patch.object(ImageCache, "download_temp", return_value=None),
    ):
        store.get_movie_poster("The Matrix", 1999)
        store.get_movie_fanart("The Matrix", 1999)

    find_movie.assert_called_once_with("tmdb-key", "The Matrix", 1999)


def test_fetch_movie_artwork_falls_back_to_fanarttv(tmp_path):
    store = _store(
        tmp_path,
        cache=ImageCache(tmp_path / "cache"),
        tmdb_api_key="tmdb-key",
        fanarttv_api_key="fanarttv-key",
    )
    movie = {"id": 603, "poster_path": None, "backdrop_path": None}  # resolved, but no TMDb image
    fanarttv_data = {"movieposter": [{"url": "https://fanart.example/poster.jpg", "likes": "5"}]}

    with (
        patch("mediainfo.stores.media_data_store.tmdb.find_movie", return_value=movie),
        patch(
            "mediainfo.stores.media_data_store.fanarttv.fetch", return_value=fanarttv_data
        ) as fetch,
        patch.object(ImageCache, "download_temp", return_value=None) as download_temp,
    ):
        store._fetch_movie_artwork("The Matrix", 1999, "poster")

    fetch.assert_called_once_with("fanarttv-key", "movies/603")
    assert download_temp.call_args.args[0].url == "https://fanart.example/poster.jpg"


def test_fetch_movie_artwork_no_fanarttv_key_skips_fallback(tmp_path):
    store = _store(tmp_path, tmdb_api_key="tmdb-key", fanarttv_api_key="")
    movie = {"id": 603, "poster_path": None, "backdrop_path": None}

    with (
        patch("mediainfo.stores.media_data_store.tmdb.find_movie", return_value=movie),
        patch("mediainfo.stores.media_data_store.fanarttv.fetch") as fetch,
    ):
        result = store._fetch_movie_artwork("The Matrix", 1999, "poster")

    fetch.assert_not_called()
    assert result is None


def test_fetch_movie_artwork_no_tmdb_match_skips_fanarttv(tmp_path):
    """fanart.tv needs the TMDb id find_movie would have resolved - if
    TMDb has no match at all, there's no id to look fanart.tv up with."""
    store = _store(tmp_path, tmdb_api_key="tmdb-key", fanarttv_api_key="fanarttv-key")

    with (
        patch("mediainfo.stores.media_data_store.tmdb.find_movie", return_value=None),
        patch("mediainfo.stores.media_data_store.fanarttv.fetch") as fetch,
    ):
        result = store._fetch_movie_artwork("Unknown Movie", None, "poster")

    fetch.assert_not_called()
    assert result is None


def test_fetch_series_artwork_via_tmdb(tmp_path):
    store = _store(tmp_path, cache=ImageCache(tmp_path / "cache"), tmdb_api_key="tmdb-key")
    show = {"id": 1399, "poster_path": "/poster.jpg", "backdrop_path": "/backdrop.jpg"}

    with (
        patch("mediainfo.stores.media_data_store.tmdb.find_tv", return_value=show) as find_tv,
        patch.object(ImageCache, "download_temp", return_value=None) as download_temp,
    ):
        result = store._fetch_series_artwork("Game of Thrones", None, "poster")

    find_tv.assert_called_once_with("tmdb-key", "Game of Thrones")
    assert download_temp.call_args.args[0].url == "https://image.tmdb.org/t/p/w500/poster.jpg"
    assert result is None


def test_fetch_series_artwork_no_tmdb_key_returns_none(tmp_path):
    store = _store(tmp_path)  # no tmdb_api_key configured
    with patch("mediainfo.stores.media_data_store.tmdb.find_tv") as find_tv:
        result = store._fetch_series_artwork("Game of Thrones", None, "poster")

    find_tv.assert_not_called()
    assert result is None


def test_fetch_series_artwork_no_match_returns_none(tmp_path):
    store = _store(tmp_path, tmdb_api_key="tmdb-key")
    with patch("mediainfo.stores.media_data_store.tmdb.find_tv", return_value=None):
        result = store._fetch_series_artwork("Unknown Show", None, "poster")

    assert result is None


def test_fetch_series_artwork_never_uses_fanarttv(tmp_path):
    """No fanart.tv fallback for series - it needs a TVDB id this store
    has no way to resolve (see _fetch_series_artwork's docstring)."""
    store = _store(tmp_path, tmdb_api_key="tmdb-key", fanarttv_api_key="fanarttv-key")
    show = {"id": 1399, "poster_path": None, "backdrop_path": None}

    with (
        patch("mediainfo.stores.media_data_store.tmdb.find_tv", return_value=show),
        patch("mediainfo.stores.media_data_store.fanarttv.fetch") as fetch,
    ):
        result = store._fetch_series_artwork("Game of Thrones", None, "poster")

    fetch.assert_not_called()
    assert result is None


@patch("mediainfo.enrichers.lrclib.requests.get")
def test_fetch_lyrics_via_lrclib_prefers_synced(mock_get, tmp_path):
    mock_get.return_value.json.return_value = [
        {"syncedLyrics": "[00:01.00] la la la", "plainLyrics": "la la la"}
    ]

    store = _store(tmp_path)
    result = store._fetch_lyrics("Led Zeppelin", "Houses of the Holy", "The Ocean")

    assert result == (b"[00:01.00] la la la", "lrclib")


@patch("mediainfo.enrichers.lrclib.requests.get")
def test_fetch_lyrics_falls_back_to_plain_when_no_synced(mock_get, tmp_path):
    mock_get.return_value.json.return_value = [{"plainLyrics": "la la la", "syncedLyrics": ""}]

    store = _store(tmp_path)
    result = store._fetch_lyrics("Led Zeppelin", "Houses of the Holy", "The Ocean")

    assert result == (b"la la la", "lrclib")


@patch("mediainfo.enrichers.lrclib.requests.get")
def test_fetch_lyrics_nothing_found_returns_none(mock_get, tmp_path):
    mock_get.return_value.json.return_value = []

    store = _store(tmp_path)
    result = store._fetch_lyrics("Led Zeppelin", "Houses of the Holy", "The Ocean")

    assert result is None


@patch("mediainfo.enrichers.lrclib.requests.get", side_effect=Exception("connection refused"))
def test_fetch_lyrics_network_error_returns_none_not_raise(mock_get, tmp_path):
    store = _store(tmp_path)
    result = store._fetch_lyrics("Led Zeppelin", "Houses of the Holy", "The Ocean")

    assert result is None


# ---------------------------------------------------------------------------
# _relocate_to_year_dir
# ---------------------------------------------------------------------------


def test_relocate_to_year_dir_moves_files(tmp_path):
    store = _store(tmp_path)
    old_dir = store.movie_dir("Alien", None)
    new_dir = store.movie_dir("Alien", 1979)
    old_dir.mkdir(parents=True)
    (old_dir / "poster.jpg").write_bytes(b"poster-bytes")
    store._write_metadata(old_dir, {"title": "Alien", "year": None})

    store._relocate_to_year_dir(old_dir, new_dir)

    assert not old_dir.exists()
    assert (new_dir / "poster.jpg").read_bytes() == b"poster-bytes"
    assert store._read_metadata(new_dir)["year"] is None  # merged as-is; caller updates year


def test_relocate_to_year_dir_merges_into_existing_destination_metadata(tmp_path):
    store = _store(tmp_path)
    old_dir = store.movie_dir("Alien", None)
    new_dir = store.movie_dir("Alien", 1979)
    old_dir.mkdir(parents=True)
    (old_dir / "poster.jpg").write_bytes(b"old-poster")
    store._write_metadata(old_dir, {"artwork": {"poster": {"path": "poster.jpg"}}})
    new_dir.mkdir(parents=True)
    store._write_metadata(new_dir, {"external_ids": {"tmdb": "348"}})

    store._relocate_to_year_dir(old_dir, new_dir)

    merged = store._read_metadata(new_dir)
    assert merged["external_ids"] == {"tmdb": "348"}
    assert merged["artwork"]["poster"]["path"] == "poster.jpg"


def test_relocate_to_year_dir_is_noop_when_old_dir_missing(tmp_path):
    store = _store(tmp_path)
    old_dir = store.movie_dir("Alien", None)
    new_dir = store.movie_dir("Alien", 1979)

    store._relocate_to_year_dir(old_dir, new_dir)  # must not raise

    assert not new_dir.exists()


def test_relocate_to_year_dir_is_noop_when_dirs_are_identical(tmp_path):
    store = _store(tmp_path)
    same_dir = store.movie_dir("Alien", 1979)
    same_dir.mkdir(parents=True)
    (same_dir / "poster.jpg").write_bytes(b"poster-bytes")

    store._relocate_to_year_dir(same_dir, same_dir)  # must not raise or delete anything

    assert (same_dir / "poster.jpg").read_bytes() == b"poster-bytes"


# ---------------------------------------------------------------------------
# Lyrics
# ---------------------------------------------------------------------------


def test_get_track_lyrics_fetches_when_missing(tmp_path):
    store = _store(tmp_path)
    lrc = "[00:01.00]The Song Remains The Same"
    with patch.object(store, "_fetch_lyrics", return_value=(lrc.encode(), "lrclib")) as fetch:
        result = store.get_track_lyrics(
            "Led Zeppelin", "Houses of the Holy", "The Song Remains The Same", year=1973
        )

    fetch.assert_called_once_with("Led Zeppelin", "Houses of the Holy", "The Song Remains The Same")
    assert result == lrc
    lrc_path = (
        store.album_dir("Led Zeppelin", "Houses of the Holy", 1973)
        / "The Song Remains The Same.lrc"
    )
    assert lrc_path.read_text(encoding="utf-8") == lrc


def test_get_track_lyrics_returns_none_when_fetch_finds_nothing(tmp_path):
    store = _store(tmp_path)
    with patch.object(store, "_fetch_lyrics", return_value=None):
        result = store.get_track_lyrics("Led Zeppelin", "Houses of the Holy", "The Rain Song")
    assert result is None


def test_get_track_lyrics_records_tracks_entry_in_album_metadata(tmp_path):
    store = _store(tmp_path)
    with patch.object(store, "_fetch_lyrics", return_value=(b"lyrics", "lrclib")):
        store.get_track_lyrics("Led Zeppelin", "Houses of the Holy", "The Ocean", year=1973)

    metadata = store._read_metadata(store.album_dir("Led Zeppelin", "Houses of the Holy", 1973))
    entry = metadata["tracks"]["The Ocean"]["lyrics"]
    assert entry["path"] == "The Ocean.lrc"
    assert entry["source"] == "lrclib"
    assert entry["last_checked"] == entry["last_updated"]


def test_lyrics_never_auto_refreshed_by_age(tmp_path):
    store = _store(tmp_path)
    item_dir = store.album_dir("Led Zeppelin", "Houses of the Holy", None)
    item_dir.mkdir(parents=True)
    (item_dir / "Dancing Days.lrc").write_text("[00:01.00]old lyrics", encoding="utf-8")
    ancient = (datetime.now(timezone.utc) - timedelta(days=10_000)).isoformat()
    store._write_metadata(
        item_dir,
        {
            "tracks": {
                "Dancing Days": {
                    "lyrics": {
                        "path": "Dancing Days.lrc",
                        "source": "lrclib",
                        "last_checked": ancient,
                        "last_updated": ancient,
                    }
                }
            },
        },
    )

    with patch.object(store, "_fetch_lyrics") as fetch:
        result = store.get_track_lyrics("Led Zeppelin", "Houses of the Holy", "Dancing Days")

    fetch.assert_not_called()
    assert result == "[00:01.00]old lyrics"


def test_refresh_track_lyrics_forces_fetch_even_when_cached(tmp_path):
    store = _store(tmp_path)
    with patch.object(store, "_fetch_lyrics", return_value=(b"first version", "lrclib")):
        store.get_track_lyrics("Led Zeppelin", "Houses of the Holy", "No Quarter", year=1973)

    with patch.object(
        store, "_fetch_lyrics", return_value=(b"corrected version", "lrclib")
    ) as fetch:
        updated = store.refresh_track_lyrics(
            "Led Zeppelin", "Houses of the Holy", "No Quarter", year=1973
        )

    fetch.assert_called_once()
    assert updated is True
    assert (
        store.get_track_lyrics("Led Zeppelin", "Houses of the Holy", "No Quarter", year=1973)
        == "corrected version"
    )


def test_refresh_track_lyrics_keeps_old_file_when_fetch_fails(tmp_path):
    store = _store(tmp_path)
    with patch.object(store, "_fetch_lyrics", return_value=(b"good lyrics", "lrclib")):
        store.get_track_lyrics("Led Zeppelin", "Houses of the Holy", "The Crunge", year=1973)

    with patch.object(store, "_fetch_lyrics", return_value=None):
        updated = store.refresh_track_lyrics(
            "Led Zeppelin", "Houses of the Holy", "The Crunge", year=1973
        )

    assert updated is False
    assert (
        store.get_track_lyrics("Led Zeppelin", "Houses of the Holy", "The Crunge", year=1973)
        == "good lyrics"
    )


def test_track_title_with_special_characters_gets_safe_lrc_filename(tmp_path):
    store = _store(tmp_path)
    with patch.object(store, "_fetch_lyrics", return_value=(b"lyrics", "lrclib")):
        result = store.get_track_lyrics("Prince", "Parade", 'Girls & Boys: "Live"/Mix', year=1986)

    assert result == "lyrics"
    item_dir = store.album_dir("Prince", "Parade", 1986)
    lrc_files = list(item_dir.glob("*.lrc"))
    assert len(lrc_files) == 1
    assert "/" not in lrc_files[0].name
    assert '"' not in lrc_files[0].name


def test_lyrics_and_artwork_share_the_same_album_metadata_file(tmp_path):
    store = _store(tmp_path)
    with patch.object(store, "_fetch_album_artwork", return_value=(b"art", "musicbrainz")):
        store.get_album_art("Led Zeppelin", "Houses of the Holy", 1973)
    with patch.object(store, "_fetch_lyrics", return_value=(b"lyrics", "lrclib")):
        store.get_track_lyrics("Led Zeppelin", "Houses of the Holy", "The Ocean", year=1973)

    metadata = store._read_metadata(store.album_dir("Led Zeppelin", "Houses of the Holy", 1973))
    assert "albumart" in metadata["artwork"]
    assert "The Ocean" in metadata["tracks"]


# ---------------------------------------------------------------------------
# get_track_wordcloud / refresh_track_wordcloud (lyrics word cloud - a
# locally-rendered derived asset, not an external fetch; see
# MediaDataStore._render_wordcloud)
# ---------------------------------------------------------------------------


def test_get_track_wordcloud_generates_when_missing(tmp_path):
    store = _store(tmp_path)
    with patch.object(store, "_fetch_lyrics", return_value=(b"[00:01.00]hello world", "lrclib")):
        store.get_track_lyrics("Manfred Mann's Earth Band", "Watch", "Davy's on the Road Again")
    with patch.object(store, "_fetch_album_artwork", return_value=(b"art-bytes", "musicbrainz")):
        store.get_album_art("Manfred Mann's Earth Band", "Watch", None)

    with patch.object(
        store, "_render_wordcloud", return_value=(b"wordcloud-bytes", "generated")
    ) as render:
        result = store.get_track_wordcloud(
            "Manfred Mann's Earth Band", "Watch", "Davy's on the Road Again"
        )

    render.assert_called_once_with(
        "[00:01.00]hello world",
        store.album_dir("Manfred Mann's Earth Band", "Watch", None) / "albumart.jpg",
    )
    expected_path = (
        store.album_dir("Manfred Mann's Earth Band", "Watch", None)
        / "Davy's on the Road Again.wordcloud_nomask.png"
    )
    assert result == expected_path
    assert expected_path.read_bytes() == b"wordcloud-bytes"


def test_get_track_wordcloud_returns_none_without_lyrics(tmp_path):
    store = _store(tmp_path)
    with (
        patch.object(store, "_fetch_lyrics", return_value=None),
        patch.object(store, "get_album_art") as get_album_art,
        patch.object(store, "_render_wordcloud") as render,
    ):
        result = store.get_track_wordcloud(
            "Manfred Mann's Earth Band", "Watch", "Davy's on the Road Again"
        )

    assert result is None
    get_album_art.assert_not_called()
    render.assert_not_called()


def test_get_track_wordcloud_returns_none_without_album_art(tmp_path):
    store = _store(tmp_path)
    with patch.object(store, "_fetch_lyrics", return_value=(b"[00:01.00]hello", "lrclib")):
        store.get_track_lyrics("Manfred Mann's Earth Band", "Watch", "Davy's on the Road Again")

    with (
        patch.object(store, "_fetch_album_artwork", return_value=None),
        patch.object(store, "_render_wordcloud") as render,
    ):
        result = store.get_track_wordcloud(
            "Manfred Mann's Earth Band", "Watch", "Davy's on the Road Again"
        )

    assert result is None
    render.assert_not_called()


def test_get_track_wordcloud_records_tracks_entry_in_album_metadata(tmp_path):
    store = _store(tmp_path)
    with patch.object(store, "_fetch_lyrics", return_value=(b"[00:01.00]hello", "lrclib")):
        store.get_track_lyrics("Manfred Mann's Earth Band", "Watch", "Davy's on the Road Again")
    with patch.object(store, "_fetch_album_artwork", return_value=(b"art", "musicbrainz")):
        store.get_album_art("Manfred Mann's Earth Band", "Watch", None)
    with patch.object(store, "_render_wordcloud", return_value=(b"wc", "generated")):
        store.get_track_wordcloud("Manfred Mann's Earth Band", "Watch", "Davy's on the Road Again")

    metadata = store._read_metadata(store.album_dir("Manfred Mann's Earth Band", "Watch", None))
    entry = metadata["tracks"]["Davy's on the Road Again"]["wordcloud"]
    assert entry["path"] == "Davy's on the Road Again.wordcloud_nomask.png"
    assert entry["source"] == "generated"
    assert entry["last_checked"] == entry["last_updated"]


def test_get_track_wordcloud_uses_cache_without_regenerating(tmp_path):
    store = _store(tmp_path)
    with patch.object(store, "_fetch_lyrics", return_value=(b"[00:01.00]hello", "lrclib")):
        store.get_track_lyrics("Manfred Mann's Earth Band", "Watch", "Davy's on the Road Again")
    with patch.object(store, "_fetch_album_artwork", return_value=(b"art", "musicbrainz")):
        store.get_album_art("Manfred Mann's Earth Band", "Watch", None)
    with patch.object(store, "_render_wordcloud", return_value=(b"first-render", "generated")):
        store.get_track_wordcloud("Manfred Mann's Earth Band", "Watch", "Davy's on the Road Again")

    with patch.object(store, "_render_wordcloud") as render:
        result = store.get_track_wordcloud(
            "Manfred Mann's Earth Band", "Watch", "Davy's on the Road Again"
        )

    render.assert_not_called()
    assert result.read_bytes() == b"first-render"


def test_refresh_track_wordcloud_forces_regeneration_even_when_cached(tmp_path):
    store = _store(tmp_path)
    with patch.object(store, "_fetch_lyrics", return_value=(b"[00:01.00]hello", "lrclib")):
        store.get_track_lyrics("Manfred Mann's Earth Band", "Watch", "Davy's on the Road Again")
    with patch.object(store, "_fetch_album_artwork", return_value=(b"art", "musicbrainz")):
        store.get_album_art("Manfred Mann's Earth Band", "Watch", None)
    with patch.object(store, "_render_wordcloud", return_value=(b"first-render", "generated")):
        store.get_track_wordcloud("Manfred Mann's Earth Band", "Watch", "Davy's on the Road Again")

    with patch.object(
        store, "_render_wordcloud", return_value=(b"second-render", "generated")
    ) as render:
        updated = store.refresh_track_wordcloud(
            "Manfred Mann's Earth Band", "Watch", "Davy's on the Road Again"
        )

    render.assert_called_once()
    assert updated is True
    assert (
        store.get_track_wordcloud(
            "Manfred Mann's Earth Band", "Watch", "Davy's on the Road Again"
        ).read_bytes()
        == b"second-render"
    )


def test_refresh_track_wordcloud_returns_false_without_lyrics(tmp_path):
    store = _store(tmp_path)
    with patch.object(store, "_fetch_lyrics", return_value=None):
        updated = store.refresh_track_wordcloud(
            "Manfred Mann's Earth Band", "Watch", "Davy's on the Road Again"
        )
    assert updated is False


def test_render_wordcloud_real_implementation(tmp_path):
    """Exercises the real mediainfo.imaging.lyrics_wordcloud.generate() call (no
    network involved - unlike the other _fetch_*'s "real implementation"
    tests, there's no external boundary to mock here)."""
    from PIL import Image

    store = _store(tmp_path)
    album_art_path = tmp_path / "art.jpg"
    Image.new("RGB", (50, 50), (120, 140, 160)).save(album_art_path)

    result = store._render_wordcloud("hello world\nhello again", album_art_path)

    assert result is not None
    content, source = result
    assert source == "generated"
    assert content[:8] == b"\x89PNG\r\n\x1a\n"


def test_render_wordcloud_logs_and_returns_none_on_failure(tmp_path):
    store = _store(tmp_path)
    result = store._render_wordcloud("hello world", tmp_path / "missing.jpg")
    assert result is None


# ---------------------------------------------------------------------------
# MediaDataConfig/MediaDataRefreshConfig validation (pydantic dataclass
# rollout - see mediainfo/config/shared.py; these two are converted
# together since MediaDataConfig nests MediaDataRefreshConfig)
# ---------------------------------------------------------------------------


def test_media_data_refresh_config_unknown_field_raises_validation_error():
    import pytest

    with pytest.raises(ValueError, match="no_such_field"):
        MediaDataRefreshConfig(no_such_field="x")


def test_media_data_config_unknown_field_raises_validation_error():
    import pytest

    with pytest.raises(ValueError, match="no_such_field"):
        MediaDataConfig(no_such_field="x")


def test_media_data_config_accepts_nested_refresh_config():
    cfg = MediaDataConfig(refresh=MediaDataRefreshConfig(movies_days=7))
    assert cfg.refresh.movies_days == 7


# ---------------------------------------------------------------------------
# Size-capped eviction (M2 - see docs/architecture-usability-review-2026-07.md)
# ---------------------------------------------------------------------------


def _write_item(dir_path, size_bytes: int, age_seconds: float, filename="poster.jpg"):
    dir_path.mkdir(parents=True, exist_ok=True)
    path = dir_path / filename
    path.write_bytes(b"x" * size_bytes)
    when = time.time() - age_seconds
    os.utime(path, (when, when))
    return path


def test_evict_by_size_does_nothing_under_the_cap(tmp_path):
    store = _store(tmp_path, max_disk_mb=100)
    movie_dir = store.movie_dir("Alien", 1979)
    _write_item(movie_dir, 100, age_seconds=1000)

    store.evict_by_size()

    assert movie_dir.exists()


def test_evict_by_size_removes_the_least_recently_used_item_first(tmp_path):
    store = _store(tmp_path)
    # Override the byte cap directly - max_disk_mb's MB granularity is too
    # coarse to express a useful cap against these tiny test files (see
    # test_cache.py's matching max_music_bytes pattern).
    store.max_disk_bytes = 150

    old_movie = store.movie_dir("Old Movie", 2000)
    new_movie = store.movie_dir("New Movie", 2020)
    _write_item(old_movie, 100, age_seconds=1000)
    _write_item(new_movie, 100, age_seconds=1)

    store.evict_by_size()

    assert not old_movie.exists()
    assert new_movie.exists()


def test_evict_by_size_deletes_the_whole_item_directory_not_just_one_file(tmp_path):
    store = _store(tmp_path)
    store.max_disk_bytes = 50

    movie_dir = store.movie_dir("Alien", 1979)
    _write_item(movie_dir, 40, age_seconds=1000, filename="poster.jpg")
    _write_item(movie_dir, 40, age_seconds=1000, filename="fanart.jpg")
    (movie_dir / "metadata.json").write_text("{}")

    store.evict_by_size()

    assert not movie_dir.exists()


def test_evict_by_size_zero_disables_the_cap(tmp_path):
    store = _store(tmp_path, max_disk_mb=0)
    movie_dir = store.movie_dir("Alien", 1979)
    _write_item(movie_dir, 10_000, age_seconds=1_000_000)

    store.evict_by_size()

    assert movie_dir.exists()


def test_evict_by_size_treats_each_album_as_its_own_unit_separate_from_the_artist(tmp_path):
    store = _store(tmp_path)
    store.max_disk_bytes = 150

    artist_dir = store.root / "music" / "Boards of Canada"
    old_album = store.album_dir("Boards of Canada", "Old Album", 1998)
    new_album = store.album_dir("Boards of Canada", "New Album", 2020)
    _write_item(artist_dir, 100, age_seconds=1000, filename="artist.jpg")
    _write_item(old_album, 100, age_seconds=2000, filename="albumart.jpg")
    _write_item(new_album, 100, age_seconds=1, filename="albumart.jpg")

    store.evict_by_size()

    # old_album (oldest) and the artist-level unit both go before enough
    # space is freed; new_album is the most recently used and survives.
    assert not old_album.exists()
    assert not (artist_dir / "artist.jpg").exists()
    assert new_album.exists()


def test_evict_by_size_evicting_artist_level_files_does_not_touch_album_subdirs(tmp_path):
    store = _store(tmp_path)

    artist_dir = store.root / "music" / "Boards of Canada"
    album_dir = store.album_dir("Boards of Canada", "Music Has the Right to Children", 1998)
    _write_item(artist_dir, 100, age_seconds=1_000_000, filename="artist.jpg")
    _write_item(album_dir, 100, age_seconds=1, filename="albumart.jpg")

    # Cap small enough that only the (much older) artist-level unit needs
    # evicting to get under it.
    store.max_disk_bytes = 150

    store.evict_by_size()

    assert not (artist_dir / "artist.jpg").exists()
    assert (album_dir / "albumart.jpg").exists()


def test_evict_by_size_prunes_the_artist_dir_once_fully_empty(tmp_path):
    store = _store(tmp_path)

    artist_dir = store.root / "music" / "Solo Artist"
    _write_item(artist_dir, 100, age_seconds=1_000_000, filename="artist.jpg")

    # Force eviction of everything regardless of cap, to exercise the
    # empty-artist-dir cleanup specifically.
    store.max_disk_bytes = 1
    store.evict_by_size()

    assert not artist_dir.exists()


def test_maybe_evict_by_size_is_self_gated(tmp_path):
    store = _store(tmp_path, max_disk_mb=1)
    movie_dir = store.movie_dir("Alien", 1979)
    _write_item(movie_dir, 10_000, age_seconds=1_000_000)

    with patch.object(store, "evict_by_size") as mock_evict:
        store.maybe_evict_by_size()
        store.maybe_evict_by_size()

    mock_evict.assert_called_once()


def test_maybe_evict_by_size_never_raises(tmp_path, caplog):
    import logging

    store = _store(tmp_path, max_disk_mb=1)
    with patch.object(store, "evict_by_size", side_effect=RuntimeError("boom")):
        with caplog.at_level(logging.ERROR, logger="mediainfo.stores.media_data_store"):
            store.maybe_evict_by_size()  # must not raise

    assert any("eviction failed" in r.message for r in caplog.records)


def test_resolve_content_cache_hit_bumps_mtime(tmp_path):
    store = _store(tmp_path)
    item_dir = store.movie_dir("Alien", 1979)
    _seed_stale_entry(store, item_dir, "poster.jpg", "poster", days_old=1)  # fresh, not stale
    path = item_dir / "poster.jpg"
    old_time = time.time() - 100_000
    os.utime(path, (old_time, old_time))
    fetch_fn = MagicMock()

    result = store._resolve_artwork(item_dir, "poster.jpg", "poster", 180, fetch_fn)

    fetch_fn.assert_not_called()  # a pure cache hit - not stale
    assert result == path
    assert path.stat().st_mtime > old_time


def test_failed_background_write_does_not_block_the_next_refresh(tmp_path):
    store = _store(tmp_path)
    path = tmp_path / "item" / "cover.jpg"
    path.parent.mkdir()
    path.write_bytes(b"old")
    entries = []

    def refresh():
        with patch.object(store, "_is_stale", return_value=True):
            served = store._resolve_content(
                path.parent,
                path.name,
                lambda metadata: None,
                lambda metadata, entry: entries.append(entry),
                1,
                lambda: (b"new", "test"),
            )
        assert served == path
        _wait_for_background_refresh(store)

    with patch.object(store, "_atomic_write_bytes", side_effect=OSError("disk full")):
        refresh()
    assert path.read_bytes() == b"old" and not entries

    refresh()
    assert path.read_bytes() == b"new" and len(entries) == 1

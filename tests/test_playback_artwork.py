"""Playback transitions using real renderers and simulated devices."""

from io import BytesIO
from unittest.mock import Mock, patch

import pytest
import requests
from PIL import Image

from mediainfo.cache import ImageCache
from mediainfo.config import EspDisplayConfig, MqttConfig, PixooConfig, UlanziConfig, VlcConfig
from mediainfo.models import Artwork, NowPlaying
from mediainfo.orchestrator import Orchestrator
from mediainfo.outputs.esp_display import EspDisplayOutput
from mediainfo.outputs.mqtt import MqttOutput
from mediainfo.outputs.pixoo import PixooOutput
from mediainfo.outputs.ulanzi import UlanziOutput
from mediainfo.sources.vlc import VlcSource


def track(title, cover=None, album="Studio"):
    return NowPlaying(
        source="sonos",
        media_type="music",
        title=title,
        subtitle="Artist",
        album=album,
        images=[cover] if cover else [],
    )


@pytest.fixture
def covers(tmp_path):
    result = []
    for color in ("red", "blue"):
        path = tmp_path / f"{color}.jpg"
        Image.new("RGB", (480, 480), color).save(path)
        result.append(Artwork(url=path.as_uri()))
    return result


def player(tmp_path, items, output, enrichers=None, **options):
    source = Mock(name="player", last_poll_failed=False)
    source.name = "sonos"
    source.get_now_playing.side_effect = items
    return Orchestrator(
        sources=[source],
        outputs=output if isinstance(output, list) else [output],
        enrichers=enrichers or [],
        cache=ImageCache(tmp_path / "cache"),
        poll_interval_seconds=5,
        rotation_interval_seconds=30,
        **options,
    )


def test_track_without_art_removes_previous_cover(tmp_path, covers):
    panel = EspDisplayOutput(EspDisplayConfig())
    app = player(tmp_path, [track("A", covers[0]), track("B")], panel)
    app._tick()
    assert panel.snapshot()[1] is not None
    app._tick()
    assert panel.snapshot()[1] is None


def test_late_cover_is_delivered_for_same_song(tmp_path, covers):
    panel = EspDisplayOutput(EspDisplayConfig())
    app = player(tmp_path, [track("A"), track("A", covers[0])], panel)
    app._tick()
    app._tick()
    assert panel.snapshot()[1] is not None


def test_title_cleanup_preserves_distinct_recordings(tmp_path, covers):
    panel = EspDisplayOutput(EspDisplayConfig())
    items = [track("Song", covers[0]), track("Song (Live)", covers[1], "Concert")]
    app = player(tmp_path, items, panel)
    app._tick()
    first = panel.snapshot()[0]
    app._tick()
    assert panel.snapshot()[0] != first
    assert panel.snapshot()[2].album == "Concert"


def test_failed_text_delivery_is_not_cleared_by_noop_image_update(tmp_path, covers):
    screen = UlanziOutput(UlanziConfig(device_ip="192.0.2.1"))
    app = player(tmp_path, [track("A", covers[0])], screen)
    with patch("mediainfo.outputs.ulanzi.requests.post", side_effect=requests.Timeout) as send:
        app._tick()
    assert send.called
    assert 0 in app.get_health()["output_errors"]


def test_bad_cover_does_not_clear_successful_text(tmp_path):
    screen = UlanziOutput(UlanziConfig(device_ip="192.0.2.1"))
    missing = Artwork(url=(tmp_path / "missing.jpg").as_uri())
    app = player(tmp_path, [track("A", missing)], screen)
    with patch("mediainfo.outputs.ulanzi.requests.post") as send:
        app._tick()
    assert send.call_args.kwargs.get("json", {}).get("text") == "Artist - A"


def test_vlc_current_art_is_scoped_to_the_current_track(tmp_path):
    source = VlcSource(VlcConfig())
    panel = EspDisplayOutput(EspDisplayConfig())
    app = player(tmp_path, [], panel)
    app.sources = [source]
    current = ["red"]

    def reply(url, **kwargs):
        response = Mock(status_code=200, headers={"Content-Type": "image/jpeg"})
        if url.endswith("/art"):
            buf = BytesIO()
            Image.new("RGB", (1024, 1024), current[0]).save(buf, "JPEG")
            response.content = buf.getvalue()
        else:
            meta = {"title": current[0], "artist": "Artist"}
            response.json.return_value = {
                "state": "playing",
                "information": {"category": {"meta": meta}},
            }
        return response

    with patch("requests.get", side_effect=reply):
        app._tick()
        first = panel.snapshot()[0]
        assert first != "idle"
        current[0] = "blue"
        app._tick()
    assert panel.snapshot()[2].title == "blue"
    assert panel.snapshot()[0] != first


def test_replacement_art_keeps_one_history_entry(tmp_path, covers):
    from mediainfo.stores.history import PlaybackHistory

    panel = EspDisplayOutput(EspDisplayConfig())
    items = [track("Song", covers[0]), track("Song", covers[1]), track("Song (Live)", covers[1])]
    app = player(tmp_path, items, panel)
    history = PlaybackHistory(str(tmp_path / "history.sqlite"))
    app._history = history
    try:
        app._tick()
        before = panel.snapshot()[0]
        app._tick()
        assert panel.snapshot()[0] != before
        assert len(history.list()) == 1
        app._tick()
        assert len(history.list()) == 2
    finally:
        history.close()


def test_enrichment_does_not_change_track_key():
    song = track("Song")
    song.capture_source()
    key = song.identity
    song.album = "Enriched"
    song.ids["catalog"] = "updated"
    assert song.identity == key
    assert song.identity != track("Song", album="Live").identity
    first, second = track("Song"), track("Song")
    first.track_id, second.track_id = "1", "2"
    assert first.identity != second.identity


def test_vlc_reuses_art_only_until_playback_stops():
    source = VlcSource(VlcConfig())
    playing = {"state": "playing", "information": {"category": {"meta": {"title": "A"}}}}
    with patch("requests.get") as get:
        get.return_value.json.side_effect = [playing, playing, {"state": "stopped"}, playing]
        before = source.get_now_playing().images[0].url
        assert source.get_now_playing().images[0].url == before
        assert source.get_now_playing() is None
        assert source.get_now_playing().images[0].url != before


def test_pixoo_retries_current_frame_before_rotation(tmp_path, covers):
    pixoo = PixooOutput(PixooConfig(ip="192.0.2.1"), ImageCache(tmp_path / "pixoo"))
    items = [track("A", covers[0])] + [track("B", covers[1]) for _ in range(3)]
    app = player(tmp_path, items, pixoo)
    attempts = []

    def post(payload):
        if payload["Command"] == "Draw/SendHttpGif":
            attempts.append(payload["PicData"])
            if len(attempts) == 2:
                raise requests.Timeout("temporary outage")
        return {"error_code": 0}

    with (
        patch.object(pixoo, "_post", side_effect=post),
        patch("mediainfo.orchestrator_artwork.random.uniform", return_value=0),
        patch("mediainfo.orchestrator.time.monotonic", return_value=100) as clock,
    ):
        app._tick()
        app._tick()
        assert len(attempts) == 2
        assert attempts[0] != attempts[1]
        assert app._next_wait_seconds() == 2
        clock.return_value += 1
        app._tick()
        assert len(attempts) == 2
        assert 0 in app.get_health()["output_errors"]
        clock.return_value += 1
        app._tick()
    assert attempts[2:] == [attempts[1]]
    assert not app.get_health()["output_errors"]


def test_pixoo_outage_coalesces_tracks_without_blocking_esp(tmp_path, covers):
    pixoo = PixooOutput(PixooConfig(ip="192.0.2.1"), ImageCache(tmp_path / "pixoo"))
    panel = EspDisplayOutput(EspDisplayConfig())
    items = [track("A", covers[0]), track("B", covers[1]), track("C", covers[0])]
    app = player(tmp_path, items, [pixoo, panel])
    with (
        patch.object(pixoo, "update", side_effect=[requests.Timeout(), None]) as send,
        patch("mediainfo.orchestrator.time.monotonic", return_value=100) as clock,
    ):
        app._tick()
        clock.return_value += 1
        app._tick()
        assert panel.snapshot()[2].title == "B"
        assert 0 in app.get_health()["output_errors"]
        clock.return_value += 1
        app._tick()
    assert [call.args[0].title for call in send.call_args_list] == ["A", "C"]
    assert panel.snapshot()[2].title == "C"
    assert not app.get_health()["output_errors"]


def test_text_retry_intervals_cap_and_reset_on_success(tmp_path):
    screen = UlanziOutput(UlanziConfig(device_ip="192.0.2.1"))
    app = player(tmp_path, [track("A") for _ in range(6)] + [track("B")], screen)
    failures = [requests.Timeout() for _ in range(5)]
    with (
        patch(
            "mediainfo.outputs.ulanzi.requests.post",
            side_effect=[*failures, Mock(), requests.Timeout()],
        ) as send,
        patch("mediainfo.orchestrator.time.monotonic", return_value=100) as clock,
    ):
        for delay in (2, 5, 10, 30, 30):
            app._tick()
            assert app._next_wait_seconds() == min(5, delay)
            assert app._retries[0].next_attempt == clock.return_value + delay
            clock.return_value += delay
        app._tick()
        assert not app.get_health()["output_errors"]
        app._tick()
        assert app._next_wait_seconds() == 2
    assert send.call_count == 7


def test_mqtt_publish_rejection_retries_latest_state(tmp_path, covers):
    import json

    with patch("mediainfo.outputs.mqtt.mqtt.Client") as client:
        output = MqttOutput(MqttConfig())
        publish = client.return_value.publish
        publish.side_effect = [Mock(rc=4), Mock(rc=0)]
        app = player(tmp_path, [track("A", covers[0]), track("B"), track("B")], output)
        with patch("mediainfo.orchestrator.time.monotonic", return_value=100) as clock:
            app._tick()
            assert 0 in app.get_health()["output_errors"]
            clock.return_value += 1
            app._tick()
            clock.return_value += 1
            app._tick()
        assert [json.loads(c.args[1])["title"] for c in publish.call_args_list] == ["A", "B"]
        assert not app.get_health()["output_errors"]


def test_pixoo_reports_device_rejection_even_with_http_success(tmp_path):
    output = PixooOutput(PixooConfig(ip="192.0.2.1"), ImageCache(tmp_path))
    with patch("mediainfo.outputs.pixoo.requests.post") as post:
        post.return_value.json.return_value = {"error_code": 7}
        with pytest.raises(OSError, match="error_code=7"):
            output.on_idle()


def test_mqtt_late_cover_does_not_repeat_track_start(tmp_path, covers):
    with patch("mediainfo.outputs.mqtt.mqtt.Client") as client:
        output = MqttOutput(MqttConfig())
        publish = client.return_value.publish
        publish.return_value.rc = 0
        app = player(tmp_path, [track("A"), track("A", covers[0])], output)
        app._tick()
        app._tick()
        publish.assert_called_once()

"""Real reload boundaries. No device or external network needed."""

import asyncio
import dataclasses
import json
import socket
import sqlite3
import threading
import time
from unittest.mock import Mock, patch

import pytest
import websocket
from websocket import create_connection

from mediainfo import __main__ as app
from mediainfo.config import AppleTvConfig, Config, HomeAssistantConfig
from mediainfo.models import NowPlaying
from mediainfo.sources.appletv import AppleTvSource
from mediainfo.sources.homeassistant import HomeAssistantSource


def _port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _config(tmp_path, port, generation=0):
    return Config.from_dict(
        {
            "priority": ["browser"],
            "sources": {
                "browser": {
                    "host": "127.0.0.1",
                    "port": port,
                    "enabled": True,
                    "token": str(generation),
                }
            },
            "library": {"db_path": str(tmp_path / "library.db")},
            "history": {"enabled": True, "db_path": str(tmp_path / "history.db")},
            "cache": {"dir": str(tmp_path / "cache")},
        }
    )


def _client(port, token):
    return create_connection(
        f"ws://127.0.0.1:{port}/ws?token={token}", timeout=2, http_no_proxy=["127.0.0.1"]
    )


def _wait(condition):
    end = time.monotonic() + 3
    while not condition():
        assert time.monotonic() < end
        time.sleep(0.01)


def _shutdown(runtime):
    runtime.stop()
    runtime.close_stores()


def test_ten_reloads_release_active_websockets_and_rebind_same_port(tmp_path):
    port = _port()
    live = app._apply_config(_config(tmp_path, port), [])
    client = None
    try:
        for i in range(10):
            source = live.state.sources[0]
            listener = source._thread
            poll = live.state.orch._thread
            watchdog = live.state.orch._watchdog_thread
            client = _client(port, i)
            client.send(json.dumps({"site": "test", "state": "playing", "title": f"song {i}"}))
            _wait(lambda: source.get_now_playing() is not None)
            assert source.get_now_playing().title == f"song {i}"
            live = app._apply_config(_config(tmp_path, port, i + 1), [], previous=live)
            assert not any(t.is_alive() for t in (listener, poll, watchdog))
            assert source._server is None
            with pytest.raises(websocket.WebSocketConnectionClosedException):
                client.recv()
            client.close()
            assert live.state.sources[0]._thread.is_alive()
            assert live.state.orch._thread.is_alive()
    finally:
        if client:
            client.close()
        _shutdown(live)
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", port))


def test_priority_only_reuses_live_connections(tmp_path):
    port = _port()
    config = _config(tmp_path, port)
    config.sources["homeassistant"] = HomeAssistantConfig(enabled=True, host="localhost", token="a")
    config.priority.append("homeassistant")
    ws = Mock()
    closed = threading.Event()
    ws.recv.side_effect = lambda: closed.wait(5) and ""
    ws.abort.side_effect = closed.set
    with patch(
        "mediainfo.sources.homeassistant.websocket.create_connection", return_value=ws
    ) as connect:
        live = app._apply_config(config, [])
        try:
            browser, ha = live.state.sources
            threads = browser._thread, ha._thread
            _wait(lambda: ws.recv.called)
            client = _client(port, 0)
            try:
                new = dataclasses.replace(config, priority=list(reversed(config.priority)))
                live = app._apply_config(new, [], previous=live)
                assert live.state.sources == [ha, browser]
                assert (browser._thread, ha._thread) == threads
                assert not closed.is_set()
                connect.assert_called_once()
                client.send(json.dumps({"site": "x", "state": "playing", "title": "still live"}))
                _wait(lambda: browser.get_now_playing() is not None)
            finally:
                client.close()
        finally:
            _shutdown(live)
        assert not any(t.is_alive() for t in threads)
        ws.close.assert_called_once()


def test_busy_port_restores_previous_runtime(tmp_path):
    port = _port()
    config = _config(tmp_path, port)
    live = app._apply_config(config, [])
    old = live.state.orch
    old.set_hitster_safe(True)
    try:
        with socket.socket() as busy:
            busy.bind(("127.0.0.1", 0))
            busy.listen()
            changed = _config(tmp_path, busy.getsockname()[1], 1)
            changed.history.db_path = str(tmp_path / "candidate.db")
            with pytest.raises(OSError, match="browser port"):
                app._apply_config(changed, [], previous=live)
        assert old is not live.state.orch
        assert live.state.orch.get_hitster_safe()
        assert live.state.orch._thread.is_alive()
        assert live.history.list() == []
        assert live.library.find_artist("x") is None
        client = _client(port, 0)
        try:
            client.send(json.dumps({"site": "test", "state": "playing", "title": "restored"}))
            _wait(lambda: live.state.sources[0].get_now_playing() is not None)
        finally:
            client.close()
        live = app._apply_config(_config(tmp_path, port, 2), [], previous=live)
    finally:
        _shutdown(live)


def test_invalid_or_failed_preparation_keeps_live_resources(tmp_path):
    port = _port()
    config = _config(tmp_path, port)
    live = app._apply_config(config, [])
    poll = live.state.orch._thread
    listener = live.state.sources[0]._thread
    try:
        for bad in (0, "x", float("nan")):
            with pytest.raises(ValueError):
                app._apply_config(
                    dataclasses.replace(config, poll_interval_seconds=bad), [], previous=live
                )
        path = tmp_path / "empty.yaml"
        path.write_text("# saving")
        with pytest.raises(ValueError):
            Config.load(path, strict_reload=True)
        changed = _config(tmp_path, port, 2)
        changed.library.db_path = str(tmp_path / "new.db")
        candidate = Mock()
        with (
            patch.object(app, "MusicLibrary", return_value=candidate),
            patch.object(app, "build_enrichers", side_effect=ValueError("broken")),
        ):
            with pytest.raises(ValueError, match="broken"):
                app._apply_config(changed, [], previous=live)
        candidate.close.assert_called_once()
        assert live.state.orch._thread is poll and poll.is_alive()
        assert live.state.sources[0]._thread is listener and listener.is_alive()
        assert live.library.find_artist("x") is None
    finally:
        _shutdown(live)


def test_store_retirement_waits_for_timed_out_reader(tmp_path):
    port = _port()
    live = app._apply_config(_config(tmp_path, port), [])
    library, history = live.library, live.history
    started, release, done = threading.Event(), threading.Event(), threading.Event()

    def lookup(item):
        started.set()
        release.wait(5)
        library.get_or_create_artist("finishing")
        done.set()

    pipeline = live.state.orch._artwork
    pipeline.enrichers = [Mock(library=library, enrich=lookup, config=None)]
    try:
        pipeline.enrich_item(
            NowPlaying("browser", "music", "test"), deadline=time.monotonic() + 0.2
        )
        assert started.is_set() and not done.is_set()
        changed = _config(tmp_path, port, 1)
        changed.library.db_path = str(tmp_path / "new.db")
        changed.history.enabled = False
        old = live.state.orch
        closed_after_join = []
        close = history.close

        def observe_close():
            closed_after_join.append(not old._thread.is_alive())
            close()

        with patch.object(history, "close", observe_close):
            live = app._apply_config(changed, [], previous=live)
        assert closed_after_join == [True]
        assert history.list() == [] and history.entry_artwork(1) is None
        release.set()
        assert done.wait(2)
        _wait(lambda: library._lookups == 0)
        with pytest.raises(sqlite3.ProgrammingError):
            library.find_artist("finishing")
    finally:
        release.set()
        _shutdown(live)


def test_apple_tv_drains_pending_tasks_and_can_restart():
    source = AppleTvSource(AppleTvConfig())
    assert source._thread is None
    for _ in range(2):
        source.start()
        source.start()
        loop, thread = source._loop, source._thread
        atv = source._atv = Mock()
        atv.close.return_value = set()
        ready = threading.Event()

        async def pending():
            ready.set()
            await asyncio.sleep(30)

        future = asyncio.run_coroutine_threadsafe(pending(), loop)
        assert ready.wait(2)
        source.stop()
        source.stop()
        atv.close.assert_called_once()
        assert loop.is_closed() and not thread.is_alive() and future.cancelled()


def test_silent_apple_tv_does_not_hold_up_stop(monkeypatch):
    monkeypatch.setattr("mediainfo.sources.appletv._GOODBYE_TIMEOUT_SECONDS", 0.05)
    source = AppleTvSource(AppleTvConfig())
    closed = []

    async def goodbye():
        try:
            await asyncio.sleep(30)  # waits for an answer that never comes
        finally:
            closed.append(True)

    source.start()
    source._atv = Mock()
    source._atv.close.side_effect = lambda: {asyncio.ensure_future(goodbye())}
    loop = source._loop
    started = time.monotonic()
    source.stop()
    assert time.monotonic() - started < 3
    assert closed == [True]
    assert loop.is_closed()


def test_home_assistant_stop_interrupts_reconnect_wait():
    source = HomeAssistantSource(HomeAssistantConfig())
    assert source._thread is None
    with patch(
        "mediainfo.sources.homeassistant.websocket.create_connection", side_effect=OSError
    ) as connect:
        source.start()
        thread = source._thread
        _wait(lambda: connect.called)
        source.stop()
        source.stop()
        assert not thread.is_alive()
        connect.assert_called_once()


def test_attach_failure_releases_new_listener_and_restores_services(tmp_path):
    port = _port()
    live = app._apply_config(_config(tmp_path, port), [])
    attached = []

    def fail_once(outputs, services):
        attached.append(services)
        if len(attached) == 1:
            raise RuntimeError("attach failed")

    try:
        with patch.object(app, "attach_services", fail_once):
            with pytest.raises(RuntimeError, match="attach failed"):
                app._apply_config(_config(tmp_path, port, 1), [], previous=live)
        assert len(attached) == 2
        attached[-1].commands.set_hitster_safe(True)
        assert live.state.orch.get_hitster_safe()
        assert live.state.orch._thread.is_alive()
        client = _client(port, 0)
        client.close()
    finally:
        _shutdown(live)


def test_ha_connection_test_waits_for_authentication_and_closes_socket():
    ws = Mock()
    closed = threading.Event()
    messages = iter(['{"type":"auth_required"}', '{"type":"auth_ok"}'])
    ws.recv.side_effect = lambda: next(messages, None) or (closed.wait(3) and "")
    ws.abort.side_effect = closed.set
    source = HomeAssistantSource(HomeAssistantConfig(token="abc", host="localhost"))
    with patch("mediainfo.sources.homeassistant.websocket.create_connection", return_value=ws):
        assert source.test_connection()[0]
    assert source._thread is None and closed.is_set()
    ws.close.assert_called_once()

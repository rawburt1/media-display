"""A payload built from old state must not be sent after newer state."""

import json
import threading
from unittest.mock import Mock

import pytest
from flask import Flask
from PIL import Image

from mediainfo.cache import ImageCache
from mediainfo.models import Artwork
from mediainfo.orchestrator import Orchestrator
from mediainfo.outputs import periodic
from tests import test_info as info
from tests import test_themes_output as themes
from tests import test_web as web
from tests.test_hitster_safe import Source, eventually, settled


def block(monkeypatch, out, name):
    entered, release = threading.Event(), threading.Event()
    real = getattr(out, name)

    def delayed(*args, **kwargs):
        entered.set()
        assert release.wait(8)
        return real(*args, **kwargs)

    monkeypatch.setattr(out, name, delayed)
    return entered, release


@pytest.mark.parametrize("view", ["web", "themes"])
def test_hitster_discards_old_rotation(tmp_path, monkeypatch, view):
    images = []
    for color in ("red", "blue"):
        path = tmp_path / (color + ".jpg")
        Image.new("RGB", (640, 640), color).save(path)
        images.append(Artwork(url=path.as_uri(), label=color))
    source = Source("sonos", "music", "Hidden song", images)
    is_web = view == "web"
    out = web._output() if is_web else themes._output(themes._presets(enabled=True))
    orch = Orchestrator(
        [source],
        [],
        [out],
        ImageCache(tmp_path / "cache"),
        poll_interval_seconds=60,
        rotation_interval_seconds=3600,
        nothing_playing_grace_seconds=600,
    )
    orch.start(manage_sources=False)
    try:
        eventually(lambda: out._image_path is not None)
        settled(orch, source, 1)
        if is_web:
            conn = web._connect(out)
            out._client_rotation[conn].next_due = 0
            action, hook = out._rotate_clients_once, "_resolve_artwork_path"
        else:
            conn = themes._FakeConn()
            with out._clients_lock:
                out._clients.add(conn)
            action, hook = out._advance_preset, "_prepare_themes"
        entered, release = block(monkeypatch, out, hook)
        thread = threading.Thread(target=action)
        thread.start()
        try:
            assert entered.wait(3)
            orch.set_hitster_safe(True)
            eventually(lambda: "{}" in conn.sent)
            settled(orch, source, 2)
            assert orch.get_health()["now_playing"] is None
        finally:
            release.set()
            thread.join(3)
        assert not thread.is_alive()
        after_clear = conn.sent[conn.sent.index("{}") + 1 :]
        assert all(not json.loads(msg) for msg in after_clear), after_clear
    finally:
        orch.stop()
        orch.join()
        out.stop()


def test_theme_stop_during_slow_rotation(tmp_path, monkeypatch):
    monkeypatch.setattr(periodic, "_JOIN_TIMEOUT_SECONDS", 0.05)
    out = themes._output(themes._presets(enabled=True))
    path = tmp_path / "cover.jpg"
    Image.new("RGB", (640, 640), "red").save(path)
    out.update(themes._music(), themes._artwork(), path)
    conn = themes._FakeConn()
    out._clients.add(conn)
    entered, release = block(monkeypatch, out, "_prepare_themes")
    out._rotation._interval_seconds = 0.01
    out.start()
    thread = out._rotation._thread
    try:
        assert entered.wait(3)
        out.stop()
        sent_at_stop = len(conn.sent)
    finally:
        release.set()
        thread.join(3)
        out.stop()
    assert not thread.is_alive()
    assert not out._owned_image_dir.exists()
    assert not conn.sent[sent_at_stop:]


@pytest.mark.parametrize("module", [web, themes, info])
def test_page_that_connects_while_the_song_is_cleared(monkeypatch, module):
    """The clear reaches the new page first; its slower first payload, built
    before the clear, must not follow."""
    out = module._output()
    handlers = {}
    sock = Mock()
    sock.app.config = {}

    def route(path, **kwargs):
        return lambda handler: handlers.setdefault(path, handler)

    sock.route = route
    app = Flask("mediainfo.outputs.web")
    out.on_new_item(themes._music(), None)
    conn = Mock()
    conn.receive.side_effect = ConnectionError
    name = "_personalized_payload" if module is web else "_get_payload"
    build = getattr(out, name)

    def cleared_meanwhile(*args):
        payload = build(*args)
        monkeypatch.setattr(out, name, build)
        out.on_idle()
        return payload

    monkeypatch.setattr(out, name, cleared_meanwhile)
    out.build_http_blueprint("", sock)
    with app.test_request_context("/ws"):
        handlers["/ws"](conn)
    assert [call.args[0] for call in conn.send.call_args_list] == ["{}"]

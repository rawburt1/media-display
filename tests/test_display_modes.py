"""Display modes: a few screens showing music or films together."""

import io
import json
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from flask import Flask
from PIL import Image

from mediainfo.app_services import AppServices, OrchestratorCommands
from mediainfo.cache import ImageCache
from mediainfo.config import (
    ConfigUiConfig,
    EspDisplayConfig,
    Pixoo16Config,
    PixooConfig,
    WebConfig,
)
from mediainfo.configui.output import ConfigUiOutput
from mediainfo.display_modes import DisplayModes, StaleVersion, role_for
from mediainfo.imaging import led_symbols, text_panel
from mediainfo.models import Artwork, NowPlaying
from mediainfo.orchestrator import Orchestrator
from mediainfo.outputs.esp_display import EspDisplayOutput
from mediainfo.outputs.pixoo import Pixoo16Output, PixooOutput
from mediainfo.outputs.ulanzi import UlanziOutput
from mediainfo.outputs.web import WebOutput
from tests.test_hitster_safe import Screen, Source, picture, run, settled  # noqa: F401
from tests.test_playback_workers import eventually

HEADERS = {"X-Requested-With": "XMLHttpRequest"}
P64, P16, ESP, WEB = ("pixoo", 0), ("pixoo16", 0), ("esp_display", 0), ("web", 0)


def pixoo(cls=Pixoo16Output, cache=None, **config):
    config_class = {Pixoo16Output: Pixoo16Config, PixooOutput: PixooConfig}[cls]
    out = cls(
        config_class(ip="device", **config), cache or SimpleNamespace(cache_dir=Path("/none"))
    )
    out.frames, out.gate, out.fail = [], threading.Event(), False
    out.gate.set()
    out.entered = threading.Event()

    def send(image, preview=True, texts=None):
        if not out.gate.is_set():
            out.entered.set()
            out.gate.wait(5)
        if out.fail:
            raise OSError("offline")
        # An animation is (frames, speed).
        frames = image[0] if isinstance(image, tuple) else [image]
        assert all(frame.size == (out.config.size,) * 2 for frame in frames)
        out.frames.append(b"".join(frame.tobytes() for frame in frames))

    out._send_image = send
    return out


def esp(**config):
    out = EspDisplayOutput(EspDisplayConfig(**config))
    out.gate = threading.Event()
    return out


def web():
    out = WebOutput(WebConfig())
    out.gate = threading.Event()
    return out


def song(title="Song", **kw):
    return NowPlaying("sonos", "music", title, "Artist", "Album", **kw)


def film(**kw):
    return NowPlaying("kodi", "movie", "Film", **kw)


# -- the model --------------------------------------------------------------


@pytest.mark.parametrize(
    "mode, music, movie, episode",
    [("normal", 0, 0, 0), ("music", 1, 0, 0), ("film", 0, 1, 1)],
)
@pytest.mark.parametrize("role", ["cover", "symbol", "text", "page"])
def test_role_table(role, mode, music, movie, episode):
    for media_type, expected in (("music", music), ("movie", movie), ("episode", episode)):
        assert role_for(role, mode, media_type) == (role if expected else None)
    assert role_for(role, mode, "wallpaper") is None
    assert role_for(None, mode, "music") is None


def test_which_screens_can_take_part():
    outputs = [
        Screen(),
        pixoo(),
        pixoo(),
        pixoo(PixooOutput),
        pixoo(PixooOutput, size=16),
        esp(label="Hall"),
        web(),
    ]
    modes = DisplayModes(outputs)
    assert [(s["type"], s["instance_index"], s["name"]) for s in modes.screens()] == [
        ("pixoo16", 0, "Pixoo 16 1"),
        ("pixoo16", 1, "Pixoo 16 2"),
        ("pixoo", 0, "Pixoo 64 1"),
        ("pixoo", 1, "Pixoo 64 2"),
        ("esp_display", 0, "Hall"),
        ("web", 0, "Web display 1"),
    ]
    assert [getattr(o, "mode_role", None) for o in outputs] == [
        None,
        "symbol",
        "symbol",
        "cover",
        "symbol",
        "text",
        "page",
    ]
    state = modes.change(modes.state().version, "music", [("pixoo16", 1), ESP])
    assert modes.indices(state) == {2, 5}


def test_refused_changes_change_nothing():
    modes = DisplayModes([pixoo(allow_media_types=["music"]), pixoo(PixooOutput), esp()])
    before = modes.state()
    for mode, members, message in [
        ("party", [ESP], "Unknown mode"),
        ("music", [], "at least one"),
        ("music", [ESP, ESP], "twice"),
        ("music", [ESP, ("esp_display", 1)], "isn't running"),
        ("music", [ESP, ("esp_display", -1)], "isn't running"),
        ("music", [P64, P16], "Pixoo 64 1 and Pixoo 16 1 have different content filters"),
    ]:
        with pytest.raises(ValueError, match=message):
            modes.change(before.version, mode, members)
    with pytest.raises(StaleVersion):
        modes.change(before.version - 1, "music", [ESP])
    assert modes.state() == before


def test_filters_that_mean_the_same_are_fine():
    only_music = {"allow_media_types": ["music"]}
    same = {**only_music, "deny_media_types": ["movie", "episode"]}
    modes = DisplayModes([esp(**only_music), pixoo(**same), pixoo(allow_media_types=["movie"])])
    state = modes.change(modes.state().version, "music", [ESP, P16])
    with pytest.raises(ValueError, match="content filters"):
        modes.change(state.version, "music", [ESP, ("pixoo16", 1)])
    # Letting nothing through isn't the same as letting everything through.
    nothing = {**only_music, "deny_media_types": ["music"]}
    modes = DisplayModes([esp(**nothing), pixoo()])
    with pytest.raises(ValueError, match="content filters"):
        modes.change(modes.state().version, "music", [ESP, P16])


def test_different_hours_are_fine():
    modes = DisplayModes([esp(active_hours="08:00-12:00"), pixoo(PixooOutput)])
    assert modes.change(modes.state().version, "film", [ESP, P64]).mode == "film"


def test_reload_keeps_the_mode_only_for_the_same_screens():
    outputs = [esp(), pixoo()]
    old = DisplayModes(outputs)
    old.change(old.state().version, "music", [ESP])
    assert DisplayModes(outputs).carry_over(old) is old
    replaced = DisplayModes([esp(), outputs[1]])
    assert replaced.carry_over(old) is replaced
    state = replaced.state()
    assert state.mode == "normal" and "Back to normal" in state.reason
    assert state.version > old.state().version
    # Two of the members no longer agree on what to show.
    old.change(old.state().version, "music", [ESP, P16])
    outputs[1].config.deny_sources = ["sonos"]
    fresh = DisplayModes(outputs)
    assert fresh.carry_over(old) is fresh and fresh.state().mode == "normal"


# -- the 16x16 symbols ------------------------------------------------------


def bar(image):
    done = {(x, y) for x in range(16) for y in (14, 15) if image.getpixel((x, y)) == (0, 255, 90)}
    assert done == {(x, y) for x, _ in done for y in (14, 15)}
    return len(done) // 2


@pytest.mark.parametrize(
    "position, duration, columns",
    [(0, 200, 0), (50, 200, 4), (100, 200, 8), (200, 200, 16), (300, 200, 16), (-5, 200, 0)]
    + [(None, 200, None), (5, None, None), (5, 0, None), (5, -1, None)]
    + [(float("nan"), 200, None), (5, float("inf"), None)],
)
def test_progress_bar(position, duration, columns):
    item = song(position_seconds=position, duration_seconds=duration)
    key = led_symbols.frame_key(item)
    assert key == ("note", columns)
    image = led_symbols.render(*key)
    assert image.size == (16, 16) and image.mode == "RGB"
    assert bar(image) == (columns or 0)
    if columns is None:
        assert image.crop((0, 14, 16, 16)).getbbox() is None


@pytest.mark.parametrize(
    "genres, symbol",
    [
        ([], "film"),
        (["Documentary"], "film"),
        (["Romance", "Sci-Fi & Fantasy"], "star"),
        (["Science Fiction"], "star"),
        (["Horror", "Romance"], "heart"),
        (["Skräck"], "ghost"),
    ],
)
def test_genre_symbols(genres, symbol):
    assert led_symbols.symbol_for(film(genres=genres)) == symbol


def test_symbols_differ_and_are_well_formed():
    pictures = {name: led_symbols.render(name, 3).tobytes() for name in led_symbols._SYMBOLS}
    assert len(set(pictures.values())) == len(pictures) == 5
    for rows, _ in led_symbols._SYMBOLS.values():
        assert {len(row) for row in rows.split()} == {16} and len(rows.split()) <= 14


# -- the text panel ---------------------------------------------------------


def text(item):
    return [line[0] for line in text_panel.lines_for(item)]


def test_text_lines():
    assert text(song()) == ["Artist", "Song", "Album"]
    assert text(NowPlaying("x", "music", "Bara titel")) == ["Bara titel"]
    assert text(film(position_seconds=0, duration_seconds=3601)) == ["Film", "61 min left"]
    assert text(film(position_seconds=3600, duration_seconds=3600)) == ["Film", "0 min left"]
    assert text(film(position_seconds=9999, duration_seconds=3600)) == ["Film", "0 min left"]
    assert text(film(position_seconds=10)) == text(film(duration_seconds=10)) == ["Film"]


@pytest.mark.parametrize("bundled", [True, False])
@pytest.mark.parametrize("size", [(480, 480), (240, 135), (64, 64), (16, 16)])
@pytest.mark.parametrize(
    "title", ["Å", "Räksmörgås på Östermalm", "ord " * 80, "x" * 300, "漢字", ""]
)
def test_any_text_fits_any_panel(monkeypatch, size, title, bundled):
    if not bundled:
        monkeypatch.setattr(text_panel, "_font_path", lambda: None)
        text_panel._font.cache_clear()
    image = text_panel.render(size, text_panel.lines_for(song(title)))
    text_panel._font.cache_clear()
    assert image.size == size
    if size[0] < 64:
        return
    left, top, right, bottom = image.getbbox()
    assert left > 0 and right < size[0] and top >= 0 and bottom <= size[1]


def test_swedish_letters_are_drawn():
    def drawn(title):
        return text_panel.render((200, 200), [(title, 1.0, (255, 255, 255))]).tobytes()

    assert len({drawn(c) for c in "AÅÄOÖ"}) == 5


# -- running ----------------------------------------------------------------


@pytest.fixture
def room(run):  # noqa: F811
    """An orchestrator with these outputs, and the config UI in front of it."""

    def start(sources, outputs, fast=False, **kw):
        orch = run(sources, outputs, **kw)
        if fast:
            # From now on, not in a minute; the song counts as new once more.
            orch.poll_interval_seconds = 0.02
            orch._hitster_changed.set()
            orch._wake.set()
            settled(orch, sources[0], sources[0].polls + 2)
        ui = ConfigUiOutput(ConfigUiConfig(enabled=True), Path("config.example.yaml"))
        names = OrchestratorCommands.__dataclass_fields__
        ui.attach(
            AppServices(commands=OrchestratorCommands(**{n: getattr(orch, n) for n in names}))
        )
        app = Flask("mediainfo.outputs.config_ui", static_folder=None)
        app.register_blueprint(ui.build_http_blueprint(""))
        client = app.test_client()

        def change(mode, *keys, version=None, status=200):
            now = client.get("/api/display-mode").get_json()["version"]
            response = client.post(
                "/api/display-mode",
                json={
                    "version": now if version is None else version,
                    "mode": mode,
                    "members": [{"type": t, "instance_index": i} for t, i in keys],
                },
                headers=HEADERS,
            )
            assert response.status_code == status, response.get_json()
            return response.get_json()

        orch.change, orch.client = change, client
        return orch

    return start


def esp_client(out):
    app = Flask("mediainfo.outputs.esp_display")
    app.register_blueprint(out.build_http_blueprint(""))
    return app.test_client()


def poll(orch, source, **changes):
    """Let the source report something else, and the poll loop see it."""
    for name, value in changes.items():
        setattr(source.item, name, value)
    settled(orch, source, source.polls + 3)


def symbol(name, columns):
    return led_symbols.render(name, columns).tobytes()


def test_one_click_changes_three_screens(room, picture, tmp_path):  # noqa: F811
    cache = ImageCache(tmp_path / "led")
    small, big, panel = pixoo(cache=cache), pixoo(PixooOutput, cache), esp()
    source = Source("sonos", "music", "Song", [picture])
    source.item.position_seconds, source.item.duration_seconds = 50, 200
    orch = room([source], [small, big, panel])
    eventually(lambda: small.frames and big.frames and panel.snapshot()[1])
    normal = small.frames[-1], big.frames[-1], panel.snapshot()[0]
    polls = source.polls

    d = orch.change("music", P16, P64, ESP)
    assert d["mode"] == "music" and all(s["chosen"] for s in d["screens"])
    eventually(lambda: small.frames[-1] == symbol("note", 4) and panel.snapshot()[0] != normal[2])
    assert big.frames[-1] == normal[1]  # the cover, as before
    assert source.polls == polls  # from what already plays
    assert esp_client(panel).get("/api/state").get_json()["title"] == "Song"

    orch.change("normal")
    eventually(lambda: (small.frames[-1], panel.snapshot()[0]) == (normal[0], normal[2]))


def test_symbol_follows_playback_without_needless_frames(room, picture):  # noqa: F811
    small = pixoo()
    source = Source("sonos", "music", "Song")  # no cover at all
    source.item.position_seconds, source.item.duration_seconds = 0, 160
    orch = room([source], [small], fast=True)
    orch.change("music", P16)
    eventually(lambda: small.frames and small.frames[-1] == symbol("note", 0))
    count = len(small.frames)
    poll(orch, source, position_seconds=9)
    assert len(small.frames) == count  # same column
    poll(orch, source, position_seconds=80)
    assert small.frames[count:] == [symbol("note", 8)]
    poll(orch, source, position_seconds=20)  # skipped back
    assert small.frames[-1] == symbol("note", 2)
    poll(orch, source, title="Next", position_seconds=20)
    assert small.frames[count + 2 :] == [symbol("note", 2)]  # another song, sent again
    poll(orch, source, duration_seconds=None)
    assert small.frames[-1] == symbol("note", None)
    count = len(small.frames)
    orch.request_rotation_now()
    poll(orch, source)
    assert len(small.frames) == count


def test_offline_screen_recovers_and_holds_up_no_one(room, picture, monkeypatch):  # noqa: F811
    monkeypatch.setattr("mediainfo.orchestrator._OUTPUT_DELAYS", (0.05,))
    small, panel = pixoo(), esp()
    source = Source("sonos", "music", "Song")
    orch = room([source], [small, panel])
    settled(orch, source, 1)
    small.gate.clear()
    orch.change("music", P16, ESP)
    assert small.entered.wait(3)
    eventually(lambda: panel.snapshot()[1])  # while the Pixoo hangs
    small.fail = True
    small.gate.set()
    eventually(lambda: 0 in orch._health.output_errors)
    small.fail, small.frames = False, []
    eventually(lambda: symbol("note", None) in small.frames)
    eventually(lambda: 0 not in orch._health.output_errors)
    assert orch.get_health()["output_diagnostics"][0]["delivery_state"] == "delivered"


def test_film_genres_and_other_media(room, picture, tmp_path):  # noqa: F811
    small, outside = pixoo(cache=ImageCache(tmp_path / "led")), Screen()
    source = Source("kodi", "episode", "Pilot")
    source.item.genres = ["Sci-Fi"]
    orch = room([source], [small, outside], fast=True)
    orch.change("film", P16)
    eventually(lambda: small.frames and small.frames[-1] == symbol("star", None))
    log = list(outside.log)
    poll(orch, source, genres=[], title="Next")
    assert small.frames[-1] == symbol("film", None)
    # Music isn't what this mode is for.
    poll(orch, source, media_type="music", title="Song", images=[picture])
    assert small.frames[-1] not in (symbol("film", None), symbol("note", None))
    assert outside.log[: len(log)] == log


def test_screen_left_out_goes_back(room, picture):  # noqa: F811
    one, two = pixoo(), pixoo()
    source = Source("sonos", "music", "Song", [picture])
    one.cache = two.cache = ImageCache(Path(picture.url[7:]).parent / "led")
    orch = room([source], [one, two])
    eventually(lambda: one.frames and two.frames)
    normal = one.frames[-1]
    orch.change("music", P16, ("pixoo16", 1))
    eventually(lambda: one.frames[-1] == two.frames[-1] == symbol("note", None))
    count = len(two.frames)
    orch.change("music", ("pixoo16", 1))
    eventually(lambda: one.frames[-1] == normal)
    settled(orch, source, 1)
    assert len(two.frames) == count


def test_no_wallpaper_over_a_symbol_and_one_after(room):
    class Wallpapers:
        rotation_interval_seconds = 3600
        asked = 0

        def get_wallpapers(self):
            self.asked += 1
            return []

    small, panel, wall = pixoo(), esp(), Wallpapers()
    source = Source("sonos", "music", "Song")
    orch = room([source], [small, panel], idle_source=wall, fast=True)
    settled(orch, source, 1)
    orch.change("music", P16, ESP)
    eventually(lambda: small.frames and small.frames[-1] == symbol("note", None))
    settled(orch, source, source.polls + 2)  # the change is done, not just begun
    asked, count = wall.asked, len(small.frames)
    poll(orch, source)
    assert wall.asked == asked and len(small.frames) == count and panel.snapshot()[1]
    orch.change("normal")
    eventually(lambda: small.frames[-1] == bytes(16 * 16 * 3))  # nothing to show
    eventually(lambda: panel.snapshot()[1] is None)


def test_hitster_wins(room):
    small, panel = pixoo(), esp()
    source = Source("sonos", "music", "Hidden")
    orch = room([source], [small, panel])
    orch.change("music", P16, ESP)
    eventually(lambda: panel.snapshot()[1] and small.frames[-1] == symbol("note", None))
    orch.set_hitster_safe(True)
    eventually(lambda: panel.snapshot() == ("idle", None, None))
    eventually(lambda: small.frames[-1] == bytes(16 * 16 * 3))
    client = esp_client(panel)
    assert client.get("/image.jpg").status_code == 404
    assert "Hidden" not in client.get("/api/state").get_data(as_text=True)
    orch.change("normal")
    orch.change("music", P16, ESP)
    settled(orch, source, 1)
    assert panel.snapshot()[1] is None and small.frames[-1] == bytes(16 * 16 * 3)
    # Off, and quickly on and off again: the symbol must come back each time.
    for _ in range(3):
        orch.set_hitster_safe(False)
        eventually(lambda: panel.snapshot()[1] and small.frames[-1] == symbol("note", None))
        orch.set_hitster_safe(True)
        orch.set_hitster_safe(False)
        settled(orch, source, 1)
        eventually(lambda: panel.snapshot()[1] and small.frames[-1] == symbol("note", None))


def test_two_tabs(room):
    orch = room([Source("sonos", "music", "Hidden Title")], [pixoo(), esp()])
    version = orch.client.get("/api/display-mode").get_json()["version"]
    orch.change("music", P16)
    d = orch.change("film", ESP, version=version, status=409)
    assert d["mode"] == "music" and d["version"] == version + 1
    assert [s["chosen"] for s in d["screens"]] == [True, False]
    assert "Hidden Title" not in json.dumps(d) and "device" not in json.dumps(d)


@pytest.mark.parametrize(
    "body",
    [
        None,
        [],
        {"mode": "music"},
        {"version": True, "mode": "music"},
        {"version": 1, "mode": ["music"]},
        {"version": 1, "mode": "music", "members": "pixoo16/0"},
        {"version": 1, "mode": "music", "members": [["pixoo16", 0]]},
        {"version": 1, "mode": "music", "members": [{"type": "pixoo16", "instance_index": True}]},
        {"version": 1, "mode": "music", "members": [{"type": "web", "instance_index": 0}]},
    ],
)
def test_bad_requests(room, body):
    orch = room([], [pixoo()])
    before = orch.get_display_mode()
    response = orch.client.post("/api/display-mode", json=body, headers=HEADERS)
    assert response.status_code == 400 and response.get_json()["ok"] is False
    assert orch.get_display_mode() == before


def test_mode_survives_a_reload(room):
    small = pixoo()
    source = Source("sonos", "music", "Song")
    old = room([source], [small])
    old.change("music", P16)
    eventually(lambda: small.frames and small.frames[-1] == symbol("note", None))
    old.stop()
    old.join()
    after = Orchestrator([source], [], [small], old.cache, 60, 3600)
    after.share_display_mode(old)
    count = len(small.frames)
    after.start(manage_sources=False)
    try:
        eventually(lambda: small.frames[count:] == [symbol("note", None)])
        assert after.get_display_mode()[0].mode == "music"
    finally:
        after.stop()
        after.join()


# -- single outputs ---------------------------------------------------------


def test_cover_role_overrides_layout_and_clock_only(tmp_path):
    path = tmp_path / "cover.png"
    Image.new("RGB", (100, 100), "red").save(path)
    cache = ImageCache(tmp_path / "cache")
    plain = pixoo(PixooOutput, cache)
    plain.update(song(), Artwork("x"), path)
    for config in (
        {"music_layout": "split"},
        {"music_layout": "banner"},
        {"music_layout": "info"},
        {"clock_only": True},
        {"music_display": "clock"},
    ):
        out = pixoo(PixooOutput, cache, **config)
        out.update(song(), Artwork("x"), path)
        usual = out.frames[-1]
        assert usual != plain.frames[-1]
        out.role = "cover"
        out.update(song(), Artwork("x"), path)
        assert out.frames[-1] == plain.frames[-1]
        count = len(out.frames)
        out.on_schedule_tick()
        assert len(out.frames) == count
        out.role = None
        if "clock" not in "".join(config):
            out.update(song(), Artwork("x"), path)
            assert out.frames[-1] != plain.frames[-1]


def test_esp_panel_text_versions(tmp_path):
    path = tmp_path / "cover.png"
    Image.new("RGB", (100, 100), "red").save(path)
    out = esp(keep_first_image=True, width=200, height=120)
    out.show_item(song("A"))
    a = out.snapshot()[0]
    out.show_item(song("B"))
    assert out.snapshot()[0] != a and out.snapshot()[2].title == "B"
    with Image.open(io.BytesIO(out.snapshot()[1])) as image:
        assert image.size == (200, 120) and not image.info.get("progressive")
    keys = [out.frame_key(film(position_seconds=p, duration_seconds=600)) for p in (241, 299, 300)]
    assert keys[0] == keys[1] != keys[2]
    # Back to normal: the cover replaces the text, although "first" is kept.
    b = out.snapshot()[0]
    out.update(song("B"), Artwork("x"), path)
    cover = out.snapshot()[0]
    assert cover != b
    Image.new("RGB", (100, 100), "blue").save(path)
    out.update(song("B"), Artwork("x"), path)
    assert out.snapshot()[0] == cover


# -- the web page -----------------------------------------------------------


@pytest.fixture
def page_room(room, tmp_path):
    def image(name, label, **flags):
        path = tmp_path / f"{name}.png"
        Image.new("RGB", (480, 480), name).save(path)
        return Artwork(url=path.as_uri(), label=label, **flags)

    class Conn:
        def __init__(self, out):
            self.sent = []
            with out._clients_lock:
                out._clients.add(self)
                out._assign_client_rotation(self)

        def send(self, data):
            self.sent.append(json.loads(data))

        @property
        def last(self):
            return self.sent[-1] if self.sent else {}

    return room, image, Conn


def test_web_shows_artist_and_lyrics(page_room):
    room, image, Conn = page_room
    out, other = web(), Screen()
    cover, artist = image("red", "Cover"), image("blue", "Artist", is_artist_photo=True)
    source = Source("sonos", "music", "<b>Song</b>", [cover, artist])
    source.item.lyrics = "La la\n<script>"
    orch = room([source], [out, other], fast=True)
    early = Conn(out)
    settled(orch, source, 1)
    orch.change("music", WEB)
    eventually(lambda: early.last.get("art_label") == "Artist" and "text" in early.last)
    assert early.last["text"] == "La la\n<script>"
    late = Conn(out)
    assert out._personalized_payload(late) == early.last
    assert "La la" not in json.dumps([out._get_payload(), orch.get_health()])
    out._rotate_clients_once()
    assert early.last["art_label"] == "Artist"

    # Lyrics that arrive or go while the pictures stay the same.
    poll(orch, source, lyrics="", title="Next")
    eventually(lambda: early.last.get("title") == "Next" and "image" in early.last)
    assert "text" not in early.last

    orch.change("normal")
    eventually(lambda: len(out._pool_urls) == 2 and "image" in early.last)
    orch.change("music", WEB)
    orch.set_hitster_safe(True)
    eventually(lambda: early.last == {})
    out._rotate_and_heartbeat()
    assert early.last == {}


def test_web_film_picture_and_description(page_room):
    room, image, Conn = page_room
    out = web()
    poster, wide = image("red", "Poster (Kodi)"), image("blue", "Fanart (Kodi)")
    source = Source("kodi", "movie", "Film", [poster, wide])
    source.item.summary = "About something."
    orch = room([source], [out], fast=True)
    conn = Conn(out)
    orch.change("film", WEB)
    eventually(lambda: conn.last.get("art_label") == "Fanart (Kodi)" and "text" in conn.last)
    poll(orch, source, images=[poster], title="Other")
    eventually(lambda: conn.last.get("art_label") == "Poster (Kodi)")


def test_web_text_survives_a_missing_picture(page_room):
    room, _, Conn = page_room
    out = web()
    source = Source("sonos", "music", "Song", [Artwork(url="file:///nowhere.png")])
    source.item.lyrics = "La la"
    orch = room([source], [out], fast=True)
    conn = Conn(out)
    settled(orch, source, 1)
    orch.change("music", WEB)
    settled(orch, source, 1)
    eventually(lambda: conn.last.get("text") == "La la")
    poll(orch, source)
    assert conn.last["text"] == "La la" and "image" not in conn.last


def test_text_screens_cannot_take_part():
    assert UlanziOutput.mode_role is None

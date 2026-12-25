"""The music quiz: clues for the players, one step at a time, and nothing more."""

import json
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote

import pytest
from flask import Flask
from PIL import Image

from mediainfo.app_services import AppServices, OrchestratorCommands, QuizCommands
from mediainfo.cache import ImageCache
from mediainfo.config import AuthConfig, ConfigUiConfig
from mediainfo.configui.output import ConfigUiOutput
from mediainfo.models import Artwork, NowPlaying
from mediainfo.orchestrator import Orchestrator
from mediainfo.quiz import Quiz, StaleCommand, parse_year
from mediainfo.stores.history import PlaybackHistory
from mediainfo.web_auth import install_auth
from tests.test_hitster_safe import Screen, Source, picture, run, settled  # noqa: F401
from tests.test_playback_workers import eventually

PASSWORD = "hemligt-löß"
BASE = {"active", "round", "round_id", "step"}


def song(title="ZXTITLE", **kw):
    return NowPlaying("sonos", "music", title, kw.pop("artist", "ZXARTIST"), "ZXALBUM", **kw)


def started(item=None, protected=lambda: True):
    quiz = Quiz(protected)
    quiz.start("sonos")
    if item is not None:
        hear(quiz, item)
    return quiz


def hear(quiz, item):
    quiz.observe(quiz.watched()[0], item, str)


def step_to(quiz, step):
    while quiz.participant_view()["step"] < step:
        view = quiz.participant_view()
        quiz.reveal_next(view["round_id"], view["step"])


# -- the rounds -------------------------------------------------------------


def test_exactly_the_revealed_fields_at_each_step():
    cover = Artwork("http://secret.test/ZXURL.jpg")
    photo = Artwork("http://secret.test/ZXPHOTO.jpg", is_artist_photo=True)
    quiz = started(song(images=[photo, cover]))
    quiz.set_year(quiz.participant_view()["round_id"], "1984")
    extra = [{}, {"year": "1984"}, {"artist": "ZXARTIST"}, {"title": "ZXTITLE"}, {"cover": True}]
    expected = {}
    round_id = quiz.participant_view()["round_id"]
    for step in range(5):
        step_to(quiz, step)
        expected |= extra[step]
        view = quiz.participant_view()
        assert view == {"active": True, "round": 1, "round_id": round_id, "step": step} | expected
        hidden = [w for w in ("1984", "ZXARTIST", "ZXTITLE") if w not in expected.values()]
        text = json.dumps([view, quiz.host_view() | {"year": None}])
        assert not any(word in text for word in [*hidden, "ZXALBUM", "secret.test", "sonos'"])
        assert (quiz.cover(round_id) is cover) == (step == 4)
    with pytest.raises(StaleCommand):
        quiz.reveal_next(round_id, 4)


def test_missing_details_are_unknown_only_when_reached():
    quiz = started(song("", artist=" "))
    assert "Unknown" not in json.dumps(quiz.participant_view())
    step_to(quiz, 4)
    view = quiz.participant_view()
    assert [view[k] for k in ("year", "artist", "title", "cover")] == ["Unknown"] * 3 + [False]
    assert quiz.cover(view["round_id"]) is None


def test_rounds_follow_the_song():
    quiz = started(song("A"))
    seen = [quiz.participant_view()["round_id"]]
    step_to(quiz, 3)
    hear(quiz, song("A", images=[Artwork("late")], year=1999))
    assert quiz.participant_view()["step"] == 3  # late details open nothing
    for title in ("B", "A"):
        hear(quiz, song(title))
        view = quiz.participant_view()
        assert view.keys() == BASE and view["step"] == 0
        seen.append(view["round_id"])
    assert len(set(seen)) == 3 and view["round"] == 3
    step_to(quiz, 2)
    hear(quiz, None)
    assert quiz.participant_view() == {"active": True, "round": 3, "round_id": None, "step": 0}
    hear(quiz, song("A"))
    assert quiz.participant_view()["round"] == 4 and quiz.participant_view().keys() == BASE
    hear(quiz, NowPlaying("sonos", "movie", "Film"))
    assert quiz.participant_view()["round_id"] is None


def test_answers_from_an_earlier_quiz_are_ignored():
    quiz = started()
    old = quiz.watched()[0]
    quiz.stop()
    quiz.observe(old, song(), str)
    assert quiz.participant_view() == {"active": False}
    quiz.start("spotify")
    quiz.observe(old, song(), str)
    assert quiz.participant_view()["round_id"] is None


def test_hide_and_stop_take_everything_back():
    quiz = started(song(images=[Artwork("x")]))
    step_to(quiz, 4)
    before = quiz.participant_view()["round_id"]
    quiz.hide()
    view = quiz.participant_view()
    assert view.keys() == BASE and view["step"] == 0 and view["round"] == 1
    assert quiz.cover(before) is None
    for command in (lambda: quiz.reveal_next(before, 0), lambda: quiz.set_year(before, 1999)):
        with pytest.raises(StaleCommand):
            command()
    quiz.stop()
    assert quiz.participant_view() == {"active": False} and quiz._round is None


def test_nothing_without_hitster_safe_mode():
    on = [True]
    quiz = started(song(images=[Artwork("x")]), lambda: on[0])
    step_to(quiz, 4)
    round_id = quiz.participant_view()["round_id"]
    on[0] = False
    assert quiz.participant_view() == {"active": False} and quiz.cover(round_id) is None
    with pytest.raises(StaleCommand):
        quiz.reveal_next(round_id, 4)


def test_double_clicks_reveal_one_step():
    quiz = started(song())
    round_id = quiz.participant_view()["round_id"]
    results = []

    def click(_):
        try:
            quiz.reveal_next(round_id, 0)
            results.append(True)
        except StaleCommand:
            results.append(False)

    with ThreadPoolExecutor(8) as pool:
        list(pool.map(click, range(32)))
    assert results.count(True) == 1 and quiz.participant_view()["step"] == 1


def test_year():
    assert [parse_year(v) for v in ("1984", 1984, " 2001 ", "", None)] == [1984, 1984, 2001] + [
        None
    ] * 2
    for bad in ("84", "19845", "abcd", "19.5", "²⁰²⁰", True, [1984], -198, 1984.0):
        with pytest.raises(ValueError):
            parse_year(bad)
    quiz = started(song(year=1999))
    assert quiz.host_view()["year"] == 1999 and quiz.host_view()["year_from_player"]
    round_id = quiz.participant_view()["round_id"]
    quiz.set_year(round_id, "")
    assert quiz.host_view()["year"] is None
    quiz.reveal_next(round_id, 0)
    with pytest.raises(StaleCommand):
        quiz.set_year(round_id, 1984)
    assert quiz.participant_view()["year"] == "Unknown"
    assert started(song(year=0)).host_view()["year"] is None


# -- while playing, over HTTP -----------------------------------------------


@pytest.fixture
def table(run, tmp_path):  # noqa: F811
    """An orchestrator, and the config UI in front of it."""

    class Table:
        def play(self, sources, outputs=(), password=PASSWORD, **kw):
            self.sources = sources
            self.orch = run(sources, list(outputs), **kw)
            self.orch.poll_interval_seconds = 0.02
            self.ui(self.orch, password)
            return self

        def ui(self, orch, password=PASSWORD):
            out = ConfigUiOutput(
                ConfigUiConfig(enabled=True, quiz_password=password), Path("config.example.yaml")
            )
            self.cache = ImageCache(tmp_path / "covers")
            commands = OrchestratorCommands(
                orch.get_hitster_safe,
                orch.set_hitster_safe,
                orch.request_artwork_refresh,
                orch.request_rotation_now,
            )
            quiz = QuizCommands(orch.quiz, orch.source_names, orch.start_quiz)
            out.attach(AppServices(commands=commands, quiz=quiz, cache=self.cache))
            app = Flask("mediainfo.outputs.config_ui", static_folder=None)
            install_auth(app, AuthConfig())
            app.register_blueprint(out.build_http_blueprint("/config"), url_prefix="/config")
            self.client = app.test_client()
            self.password = password

        def get(self, path, **headers):
            response = self.client.get("/config/api/quiz/" + path, headers=headers)
            assert response.headers["Cache-Control"] == "no-store"
            return response

        def host(self, path, status=200, password=None, **body):
            headers = {
                "X-Requested-With": "XMLHttpRequest",
                "X-Quiz-Password": quote(self.password if password is None else password),
            }
            response = self.client.post("/config/api/quiz/" + path, json=body, headers=headers)
            assert response.status_code == status, response.get_json()
            assert response.headers["Cache-Control"] == "no-store"
            return response.get_json()

        def view(self):
            return self.get("display").get_json()

        def reveal(self, step):
            while (view := self.view())["step"] < step:
                self.host("next", round_id=view["round_id"], step=view["step"])
            return self.view()

        def begin(self, source="sonos"):
            self.host("start", source=source)
            eventually(lambda: self.view()["round_id"])

        def switch(self, **changes):
            source = self.sources[0]
            for name, value in changes.items():
                setattr(source.item, name, value)
            settled(self.orch, source, source.polls + 3)

    return Table()


@pytest.fixture
def cover(tmp_path):
    path = tmp_path / "ZXFILE.png"
    Image.new("RGB", (480, 480), "red").save(path)
    return Artwork(url=path.as_uri())


def test_a_whole_quiz(table, cover, picture, tmp_path, caplog):  # noqa: F811
    caplog.set_level(logging.DEBUG)
    screen = Screen()
    history = PlaybackHistory(str(tmp_path / "h.db"))
    source = Source("sonos", "music", "ZXTITLE (Remastered 2011)", [cover])
    source.item.subtitle = "ZXARTIST"
    table.play([source, Source("kodi", "movie", "Film", [picture])], [screen], history=history)
    table.orch.set_hitster_safe(True)
    eventually(lambda: screen.shown == "Film")
    settled(table.orch, source, source.polls + 1)
    earlier = len(history.list())
    caplog.clear()
    table.begin()
    d = table.host("year", round_id=table.view()["round_id"], year="1984")
    assert d["year"] == 1984 and d["sources"] == ["sonos", "kodi"]
    assert "ZX" not in json.dumps([d, table.view(), table.orch.get_health()], default=str)
    round_id = table.view()["round_id"]
    assert table.get("cover/" + round_id).status_code == 404
    view = table.reveal(4)
    assert (view["year"], view["artist"], view["title"]) == ("1984", "ZXARTIST", "ZXTITLE")
    picture = table.get("cover/" + round_id)
    assert picture.status_code == 200 and picture.data
    assert "ZX" not in str(picture.headers)

    # The same cover, but another song.
    table.switch(title="ZXNEXT")
    view = table.view()
    assert view.keys() == BASE and view["step"] == 0 and view["round"] == 2
    assert table.get("cover/" + round_id).status_code == 404
    assert table.host("next", 409, round_id=round_id, step=0)["round"] == 2

    assert screen.shown == "Film" and not any("ZX" in (t or "") for t in screen.log[1:])
    table.host("stop")
    assert table.view() == {"active": False}
    assert table.orch.get_hitster_safe()
    settled(table.orch, source, source.polls + 1)
    assert screen.shown == "Film" and len(history.list()) == earlier
    assert "ZXNEXT" not in caplog.text and "ZXARTIST" not in caplog.text
    assert PASSWORD not in caplog.text


def test_source_is_read_once_and_only_as_long_as_needed(table):
    film, music = Source("kodi", "movie", "Film"), Source("sonos", "music", "Song")
    screen = Screen()
    table.play([film, music], [screen])
    settled(table.orch, film, film.polls + 1)
    polls = music.polls
    settled(table.orch, film, film.polls + 5)
    assert music.polls == polls  # the film is enough for every screen
    table.begin()
    before = film.polls, music.polls
    settled(table.orch, film, film.polls + 5)
    assert abs((film.polls - before[0]) - (music.polls - before[1])) <= 1
    assert table.view()["round"] == 1 and table.orch.get_health()["now_playing"]["title"] == "Film"
    table.host("stop")
    settled(table.orch, film, film.polls + 2)
    polls = music.polls
    settled(table.orch, film, film.polls + 5)
    assert music.polls == polls


def test_only_the_chosen_music_source_counts(table):
    one, two = Source("sonos", "music", "One"), Source("spotify", "music", "Two")
    table.play([one, two], [Screen()])
    table.begin("spotify")
    assert table.reveal(3)["title"] == "Two"
    table.begin("sonos")
    assert table.view()["round"] == 1 and table.reveal(3)["title"] == "One"


def test_lost_contact_hides_the_clues(table):
    source = Source("sonos", "music", "Song")
    table.play([source], [Screen()], backoff_initial_seconds=0.3, backoff_max_seconds=0.3)
    table.begin()
    table.reveal(3)
    source.last_poll_failed = True
    eventually(lambda: table.view().keys() == BASE and table.view()["round_id"] is None)
    polls = source.polls
    settled(table.orch, source, polls)
    assert source.polls <= polls + 1  # backed off
    source.last_poll_failed = False
    eventually(lambda: table.view()["round_id"])
    assert table.view()["step"] == 0 and table.view()["round"] == 2


def test_hitster_safe_cannot_be_switched_off_meanwhile(table):
    screen = Screen()
    table.play([Source("sonos", "music", "Song")], [screen])
    table.begin()
    log = len(screen.log)
    headers = {"X-Requested-With": "XMLHttpRequest"}
    response = table.client.post(
        "/config/api/hitster-safe", json={"enabled": False}, headers=headers
    )
    assert response.status_code == 409 and response.get_json()["enabled"] is True
    table.orch.set_hitster_safe(False)  # what the MQTT switch calls
    assert table.orch.get_hitster_safe() and table.view()["active"]
    assert "Song" not in screen.log[log:]
    table.host("stop")
    response = table.client.post(
        "/config/api/hitster-safe", json={"enabled": False}, headers=headers
    )
    assert response.get_json() == {"enabled": False} and not table.orch.get_hitster_safe()


@pytest.mark.parametrize("path", ["start", "year", "next", "hide", "stop"])
def test_every_command_needs_the_password(table, path):
    table.play([Source("sonos", "music", "Song")])
    table.begin()
    before = table.view()
    for wrong in ("", "fel", PASSWORD + "x"):
        d = table.host(
            path, 401, password=wrong, source="sonos", round_id=before["round_id"], step=0
        )
        assert d.keys() == {"ok", "error"}
    assert table.get("host").status_code == 401
    assert table.view() == before
    bare = table.client.post("/config/api/quiz/" + path, headers={"X-Quiz-Password": "x"})
    assert bare.status_code == 403  # the usual protection against other sites


def test_off_without_a_password(table):
    table.play([Source("sonos", "music", "Song")], password="")
    table.host("start", 503, source="sonos")
    assert table.get("host").status_code == 503
    assert table.view() == {"active": False}
    assert not table.orch.quiz.running() and not table.orch.get_hitster_safe()


def test_bad_values(table):
    table.play([Source("sonos", "music", "Song")])
    for source in (None, "spotify", ["sonos"]):
        assert "isn't running" in table.host("start", 400, source=source)["error"]
    assert not table.orch.get_hitster_safe()
    table.host("next", 409, round_id=None, step=0)
    table.begin()
    round_id = table.view()["round_id"]
    assert "four digits" in table.host("year", 400, round_id=round_id, year="84")["error"]
    for step in ("0", None, True, 1, -1):
        table.host("next", 409, round_id=round_id, step=step)
    assert table.view()["step"] == 0


@pytest.mark.parametrize("change", ["hide", "stop", "song"])
def test_slow_cover_is_dropped(table, cover, monkeypatch, change):
    table.play([Source("sonos", "music", "Song", [cover])])
    table.begin()
    round_id = table.reveal(4)["round_id"]
    entered, release = threading.Event(), threading.Event()
    real = table.cache.get_path

    def slow(*args, **kw):
        path = real(*args, **kw)
        entered.set()
        assert release.wait(5)
        return path

    monkeypatch.setattr(table.cache, "get_path", slow)
    with ThreadPoolExecutor(1) as pool:
        reply = pool.submit(table.client.get, "/config/api/quiz/cover/" + round_id)
        assert entered.wait(3)
        table.switch(title="Next") if change == "song" else table.host(change)
        release.set()
        assert reply.result(5).status_code == 404


def test_missing_cover_file_says_nothing(table, caplog):
    table.play([Source("sonos", "music", "Song", [Artwork(url="file:///ZXNOWHERE.png")])])
    table.begin()
    view = table.reveal(4)
    caplog.clear()
    assert table.get("cover/" + view["round_id"]).status_code == 404
    assert table.view()["title"] == "Song"


def test_reload_starts_the_round_over(table, tmp_path):
    source, screen = Source("sonos", "music", "Song"), Screen()
    table.play([source], [screen])
    table.begin()
    table.reveal(3)
    old = table.orch
    old.stop()
    old.join()
    for sources in ([source], [Source("kodi", "movie", "Film")]):
        new = Orchestrator(sources, [], [screen], ImageCache(tmp_path / "c"), 60, 3600)
        new.share_hitster_safe(old)
        table.ui(new)
        assert new.get_hitster_safe()
        if sources == [source]:
            assert table.view().keys() == BASE and table.view()["round_id"] is None
        else:
            assert table.view() == {"active": False}
        new.start(manage_sources=False)
        try:
            if sources == [source]:
                eventually(lambda: table.view()["round_id"])
                assert table.view()["step"] == 0
            assert screen.shown is None
        finally:
            new.stop()
            new.join()


def test_players_page_holds_no_clues(table):
    table.play([Source("sonos", "music", "ZXTITLE")])
    table.begin()
    table.reveal(4)
    response = table.client.get("/config/quiz")
    assert response.headers["Cache-Control"] == "no-store"
    page = response.get_data(as_text=True)
    assert "ZXTITLE" not in page and "<title>Quiz</title>" in page and '"/config"' in page

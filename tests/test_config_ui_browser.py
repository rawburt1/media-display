"""Config UI views that need a real browser (see test_config_ui_playwright_smoke
for the server and page fixtures, which skip without Playwright)."""

import base64
import io
import json
from types import SimpleNamespace

import pytest
import yaml
from flask import Flask
from PIL import Image

from mediainfo import wiring
from mediainfo.cache import ImageCache
from mediainfo.config import Config, WebConfig
from mediainfo.models import Artwork
from mediainfo.orchestrator import Orchestrator
from mediainfo.outputs.http_server import SharedHttpServer
from mediainfo.outputs.web import WebOutput
from tests.test_hitster_safe import Screen, Source

pytest.importorskip("playwright.sync_api")

from tests.test_config_ui_playwright_smoke import (  # noqa: E402, F401
    live_app_url,
    page,
    scratch_config_path,
)


def open_ui(page, section):  # noqa: F811
    page.goto(f"{page.base_url}/config/#{section}", wait_until="networkidle")


def with_screens(page, by_id):  # noqa: F811
    """Answer /api/ui/components with these screens on the given outputs."""

    def handle(route):
        components = route.fetch().json()
        for component in components:
            component["screens"] = by_id.get(component["id"], [])
        route.fulfill(json=components)

    page.route("**/api/ui/components", handle)


def screen(index, reason="selected", state="delivered", retry=None, ago=None, label=""):
    diagnostics = {
        "selection_reason": reason,
        "delivery_state": state,
        "retry_in_seconds": retry,
        "last_success_ago_seconds": ago,
    }
    return {"instance_index": index, "label": label, "diagnostics": diagnostics}


def test_why_is_nothing_showing(page, tmp_path):  # noqa: F811
    screens = [
        screen(0, state="retrying", retry=5, ago=300),
        screen(1, ago=12, label="<b>Kitchen</b>"),
        screen(2, "screen_off", "idle"),
        screen(3, "hidden_music", "idle"),
        {"instance_index": 4, "label": "", "diagnostics": None},
    ]
    with_screens(page, {"outputs.pixoo": screens})
    page.set_viewport_size({"width": 375, "height": 800})
    open_ui(page, "displays")
    summary = page.locator("[id='screens-outputs.pixoo']")
    summary.focus()
    page.keyboard.press("Enter")
    page.wait_for_selector(".screen-row >> nth=0", state="visible", timeout=5000)
    rows = page.locator(".screen-row")
    assert [t.split("\n")[0] for t in rows.all_inner_texts()] == [
        "Screen 1",
        "<b>Kitchen</b>",
        "Screen 3",
        "Screen 4",
        "Screen 5",
    ]
    assert "Next try in 5 seconds" in rows.nth(0).inner_text()
    assert "Last successful update 12 seconds ago" in rows.nth(1).inner_text()
    badges = page.locator(".screen-row .badge")
    # A panel that is off on schedule isn't shown as broken.
    assert "b-error" in badges.nth(0).get_attribute("class")
    assert "b-error" not in badges.nth(2).get_attribute("class")
    assert "Hitster" in rows.nth(3).inner_text()
    assert "No details" in rows.nth(4).inner_text()
    assert page.evaluate("document.documentElement.scrollWidth") <= 375

    # A refresh keeps the list open and the keyboard where it was.
    page.evaluate("fetchComponents()")
    page.wait_for_timeout(300)
    assert rows.nth(0).is_visible()
    assert page.evaluate("document.activeElement.id") == "screens-outputs.pixoo"
    assert page.console_errors == [], json.dumps(page.console_errors)
    page.screenshot(path=tmp_path / "screens.png", full_page=True)


def png(color):
    buf = io.BytesIO()
    Image.new("RGB", (16, 16), color).save(buf, "PNG")
    return base64.b64encode(buf.getvalue()).decode()


def test_led_preview_of_what_is_showing_now(page, tmp_path):  # noqa: F811
    state = {"state": "ready", "version": 1, "delay": 0}
    asked = []

    def screens(route):
        if state["state"] == "offline":
            route.abort()
            return
        shared = {"state": state["state"], "version": state["version"]}
        route.fulfill(
            json={
                "ok": True,
                "screens": [
                    {"type": "pixoo16", "instance_index": 0, "label": "", "size": 16, **shared},
                    {"type": "pixoo", "instance_index": 0, "label": "Hall", "size": 64, **shared},
                ],
            }
        )

    def current(route):
        asked.append(route.request.post_data_json)
        version = state["version"]
        image = png({1: "red", 2: "blue"}[version])
        previews = [
            {"size": 16, "type": "pixoo16", "instance_index": 0, "simulated": False}
            | {"profile": "auto", "used_profile": "pop_art", "pinned": False, "image": image},
            {"size": 64, "type": None, "instance_index": None, "simulated": True}
            | {"profile": "legacy", "used_profile": "legacy", "pinned": False, "image": image},
        ]
        answer = {"ok": True, "state": "ready", "version": version, "previews": previews}
        if state["delay"]:
            held.append((route, answer))
        else:
            route.fulfill(json=answer)

    held = []
    page.route("**/api/preview/pixoo/screens", screens)
    page.route("**/api/preview/pixoo/current", current)
    open_ui(page, "component/outputs.pixoo16")
    pictures = page.locator("#led-current img")
    assert not asked  # nothing is fetched until asked for
    page.click("text=Showing now")
    pictures.nth(1).wait_for(timeout=3000)
    widths = [pictures.nth(i).bounding_box()["width"] for i in (0, 1)]
    assert widths[0] == widths[1] > 100
    text = page.inner_text("#led-current")
    assert "auto, chose pop art" in text and "simulated" in text
    assert asked[0]["source"] == {"type": "pixoo16", "instance_index": 0}
    page.screenshot(path=tmp_path / "led.png", full_page=True)

    # No new version: nothing is rendered again.
    page.wait_for_timeout(2300)
    assert len(asked) == 1

    # The song changes, and Hitster-safe is switched on before the reply.
    red = pictures.first.get_attribute("src")
    state.update(version=2, delay=1)
    page.wait_for_function("ledAbort !== null", timeout=4000)
    page.evaluate("clearLedPicture('')")
    assert pictures.count() == 0
    state["state"] = "hidden"
    for route, answer in held:
        try:
            route.fulfill(json=answer)
        except Exception:  # the page has cancelled it
            pass
    page.wait_for_selector("text=Music is hidden", timeout=4000)
    assert pictures.count() == 0

    state.update(state="ready", delay=0)
    pictures.first.wait_for(timeout=4000)
    assert pictures.first.get_attribute("src") != red
    state["state"] = "offline"
    page.wait_for_selector("text=No contact", timeout=4000)
    assert pictures.count() == 0

    # Back to uploading, then away: polling stops.
    state["state"] = "ready"
    page.click("text=Uploaded picture")
    assert page.is_visible("#pixoo-preview-file")
    page.click("text=Showing now")
    pictures.first.wait_for(timeout=4000)
    page.evaluate("location.hash = 'media'")
    page.wait_for_function("ledTimer === null && ledNow === null", timeout=4000)
    assert [e for e in page.console_errors if "ERR_FAILED" not in e] == []
    storage = page.evaluate("JSON.stringify(localStorage) + JSON.stringify(sessionStorage)")
    assert "base64" not in storage and red[-40:] not in storage


def test_hitster_button_clears_the_led_preview_at_once(page):  # noqa: F811
    open_ui(page, "component/outputs.pixoo16")
    page.evaluate("ledNow = {previews: [], version: 1, source: 'pixoo16/0'}")
    page.evaluate("toggleHitsterSafe()")
    assert page.evaluate("ledNow") is None


def test_test_mode(page, tmp_path):  # noqa: F811
    open_ui(page, "dashboard")
    page.evaluate("SIM_STEP_MS = 150")
    page.click("text=Test mode")
    page.wait_for_selector("text=Step 1 of 5")
    assert "simulated" in page.inner_text("#section-dashboard .lede")
    assert page.is_disabled("#sim-prev")
    page.screenshot(path=tmp_path / "sim.png")
    page.click("#sim-play")
    page.wait_for_selector("text=Step 5 of 5", timeout=5000)
    assert page.inner_text("#sim-play") == "Play" and page.is_disabled("#sim-next")
    assert "Next try in 2 seconds" in page.inner_text(".sim-screen >> nth=0")

    # Another tab has its own step.
    other = page.context.browser.new_page()
    other.goto(f"{page.base_url}/config/#dashboard/test", wait_until="networkidle")
    other.wait_for_selector("text=Step 1 of 5")
    page.evaluate("fetchDashboard()")  # the regular refresh leaves the view alone
    page.wait_for_timeout(200)
    assert page.is_visible("text=Step 5 of 5")

    # An error can be recovered from.
    page.route("**/api/simulation*", lambda route: route.abort())
    page.click("#sim-prev")
    page.wait_for_selector("text=Try Start over", timeout=3000)
    page.unroute("**/api/simulation*")
    page.click("text=Start over >> nth=0")
    page.wait_for_selector("text=Step 1 of 5", timeout=3000)

    # Closing cancels the timer and a reply on its way.
    page.evaluate("SIM_STEP_MS = 100000")
    page.click("#sim-play")
    page.wait_for_function("simTimer !== null")
    page.click("text=Close")
    page.wait_for_function("simTimer === null && simAbort === null && !simPlaying")
    page.wait_for_selector("#sim-body", state="detached", timeout=3000)
    assert [e for e in page.console_errors if "ERR_FAILED" not in e] == []


def test_display_mode_page(page, tmp_path):  # noqa: F811
    state = {"mode": "normal", "version": 7, "reason": "", "chosen": [], "conflict": False}
    posted = []

    def answer():
        screens = [
            {"type": "pixoo16", "instance_index": 0, "name": "<b>Hall</b>"},
            {"type": "esp_display", "instance_index": 0, "name": "ESP32 display 1"},
        ]
        for s in screens:
            s["chosen"] = s["type"] in state["chosen"]
        return {k: state[k] for k in ("mode", "version", "reason")} | {"screens": screens}

    def handle(route):
        if route.request.method == "GET":
            route.fulfill(json={"ok": True, **answer()})
            return
        body = route.request.post_data_json
        posted.append(body)
        if state["conflict"]:
            state.update(conflict=False, mode="film", version=9, chosen=["esp_display"])
            route.fulfill(status=409, json={"ok": False, "error": "Changed elsewhere.", **answer()})
            return
        members = [m["type"] for m in body["members"]] if body["mode"] != "normal" else []
        state.update(mode=body["mode"], version=body["version"] + 1, chosen=members)
        route.fulfill(json={"ok": True, **answer()})

    page.route("**/api/display-mode", handle)
    open_ui(page, "displays/mode")
    boxes = page.locator("#mode-panel input")
    boxes.first.check()
    page.evaluate("fetchDisplayMode()")  # polling leaves the ticks alone
    page.evaluate("fetchDashboard()")
    page.wait_for_timeout(200)
    assert boxes.first.is_checked() and not boxes.nth(1).is_checked()
    page.click("#mode-panel button:has-text('Music')")
    page.wait_for_selector("#mode-panel button[aria-pressed=true]:has-text('Music')")
    assert posted[0] == {
        "version": 7,
        "mode": "music",
        "members": [{"type": "pixoo16", "instance_index": 0}],
    }
    assert page.inner_text(".mode-screen >> nth=0").startswith("<b>Hall</b>")
    page.screenshot(path=tmp_path / "mode.png")

    state["conflict"] = True
    page.click("#mode-panel button:has-text('Normal')")
    page.wait_for_selector("text=Changed elsewhere.")
    assert page.is_visible("#mode-panel button[aria-pressed=true]:has-text('Film')")
    assert boxes.nth(1).is_checked() and not boxes.first.is_checked()
    page.click("#mode-panel button:has-text('Normal')")
    page.wait_for_selector("#mode-panel button[aria-pressed=true]:has-text('Normal')")
    assert [e for e in page.console_errors if "409" not in e] == []
    page.evaluate("location.hash = 'media'")
    page.evaluate("clearInterval(modeTimer)")


def test_web_page_with_text_beside_the_picture(page, tmp_path):  # noqa: F811
    app = Flask("mediainfo.outputs.web")
    out = WebOutput(WebConfig())
    app.register_blueprint(out.build_http_blueprint(""))
    html = app.test_client().get("/").get_data(as_text=True)
    page.route("http://display.test/", lambda r: r.fulfill(body=html, content_type="text/html"))
    image = "data:image/png;base64," + png("red")
    page.goto("http://display.test/")

    def show(**extra):
        data = {"source": "x", "title": "<i>T</i>", "image": image, **extra}
        page.evaluate("data => applyState(data)", data)

    show()
    page.wait_for_selector("#art-container img.visible")
    assert not page.is_visible("#text")
    assert page.locator("#art-container").bounding_box()["width"] == page.viewport_size["width"]
    show(text="<b>One</b>\nTwo")
    assert page.inner_text("#text") == "<b>One</b>\nTwo" and page.inner_text("#title") == "<i>T</i>"
    page.wait_for_timeout(1200)  # the picture fades in
    page.screenshot(path=tmp_path / "text.png")
    small = page.evaluate("document.getElementById('text').style.fontSize")
    show(text="A long line of words. " * 400)
    assert page.evaluate("document.getElementById('text').style.fontSize") != small
    art, box = (page.locator(q).bounding_box() for q in ("#art-container", "#text"))
    assert art["x"] + art["width"] <= box["x"] + 1
    assert box["y"] + box["height"] <= page.locator("#meta").bounding_box()["y"] + 1
    page.evaluate("applyState({})")
    assert not page.is_visible("#text") and page.inner_text("body").strip() == ""


@pytest.fixture
def quiz_app(tmp_path):
    """The real web server and poll loop, with made-up players and a screen."""
    colors = {"ZXONE": "red", "ZXTWO": "blue"}
    covers = {}
    for title, color in colors.items():
        path = tmp_path / f"{title}.png"
        Image.new("RGB", (480, 480), color).save(path)
        covers[title] = [Artwork(url=path.as_uri())]
    music, film = (
        Source("sonos", "music", "ZXONE", covers["ZXONE"]),
        Source("kodi", "movie", "Film"),
    )
    film.item.images = covers["ZXTWO"]
    raw = {
        "http": {"host": "127.0.0.1", "port": 0},
        "cache": {"dir": str(tmp_path / "cache")},
        "history": {"enabled": False},
        "outputs": {"config": [{"enabled": True, "quiz_password": "spelledare"}]},
    }
    config_path = tmp_path / "config.yaml"
    config_path.write_text(json.dumps(raw))
    config = Config.from_dict(raw)
    cache = ImageCache(config.cache.dir)
    server = SharedHttpServer(config.http, config.auth)
    outputs = wiring.instantiate_outputs(config, config_path, cache, server)
    screen = Screen()
    orch = Orchestrator([music, film], [], [*outputs, screen], cache, 0.05, 3600)
    services = wiring.build_app_services(orch, config, [*outputs, screen], None, None, None, cache)
    wiring.attach_services(outputs, services)
    server.start()
    orch.start(manage_sources=False)
    try:
        yield SimpleNamespace(
            url=f"http://127.0.0.1:{server._server.server_port}/config",
            music=music,
            covers=covers,
            screen=screen,
            orch=orch,
        )
    finally:
        orch.stop()
        orch.join()
        server.stop()
        for output in outputs:
            output.stop()


def test_quiz_for_host_and_players(page, quiz_app, tmp_path):  # noqa: F811
    browser = page.context.browser
    host, players = (
        browser.new_page(viewport={"width": 375, "height": 800}),
        browser.new_page(viewport={"width": 1920, "height": 1080}),
    )
    replies = []
    players.on("response", lambda r: "/api/quiz/display" in r.url and replies.append(r.text()))
    try:
        players.goto(quiz_app.url + "/quiz")
        players.wait_for_selector("text=Waiting for the quiz")
        host.goto(quiz_app.url + "/#dashboard/quiz", wait_until="networkidle")
        host.fill("#quiz-password", "fel")
        host.click("text=Continue")
        host.wait_for_selector("text=Wrong quiz password.")
        host.fill("#quiz-password", "spelledare")
        host.click("text=Continue")
        host.click("text=Start quiz")
        host.wait_for_selector("text=Round 1")
        assert "ON" in host.locator("#hitster-safe-btn").text_content()
        host.fill("#quiz-year", "1984")
        host.wait_for_timeout(2300)  # polling leaves the typed year alone
        assert host.input_value("#quiz-year") == "1984"
        host.click("text=Save year")
        host.wait_for_selector("text=Saved: 1984.")
        players.wait_for_selector("text=Listen")
        assert not any("ZX" in r or "1984" in r for r in replies)

        assert host.inner_text("#quiz-next") == "Show year"
        host.click("#quiz-next")
        players.wait_for_selector("text=1984")
        host.wait_for_selector("text=Show artist")
        host.click("#quiz-next")
        players.wait_for_selector("text=Artist")
        assert "ZX" not in "".join(replies) and "ZX" not in host.content() + players.content()
        players.reload()
        players.wait_for_selector("text=1984")
        assert players.locator("img").count() == 0
        for wanted in ("Show title", "Show cover"):
            host.wait_for_selector(f"text={wanted}")
            host.click("#quiz-next")
        host.wait_for_selector("text=Showing everything")
        players.wait_for_selector("img")
        players.screenshot(path=tmp_path / "players.png")
        host.screenshot(path=tmp_path / "host.png", full_page=True)
        assert host.evaluate("document.documentElement.scrollWidth") <= 375
        box = players.locator("#quiz").bounding_box()
        assert box["y"] >= 0 and box["y"] + box["height"] <= 1080

        # Another song: hidden at once, and an old click does nothing.
        old = host.evaluate("[quizData.round_id, 0]")
        quiz_app.music.item.title = "ZXTWO"
        quiz_app.music.item.images = quiz_app.covers["ZXTWO"]
        players.wait_for_selector("text=Round 2")
        assert players.locator("img").count() == 0 and "ZX" not in players.content()
        host.evaluate("([id, step]) => quizCommand('next', {round_id: id, step: step})", old)
        host.wait_for_selector("text=has changed since")
        assert host.inner_text("#quiz-next") == "Show year"

        # The song changes while the cover is on its way.
        held = []
        players.route("**/api/quiz/cover/*", lambda route: held.append(route))
        for wanted in ("Show year", "Show artist", "Show title", "Show cover"):
            host.wait_for_selector(f"text={wanted}")
            host.click("#quiz-next")
        players.wait_for_function("document.querySelector('.title')")
        for _ in range(50):
            if held:
                break
            players.wait_for_timeout(50)
        quiz_app.music.item.title = "ZXONE"
        players.wait_for_selector("text=Round 3")
        body = base64.b64decode(png("green"))
        held[0].fulfill(body=body, content_type="image/png")
        players.wait_for_timeout(300)
        assert players.locator("img").count() == 0

        # Lost contact clears the page, and it comes back by itself.
        host.wait_for_selector("text=Show year")
        host.click("#quiz-next")
        players.wait_for_selector("text=Unknown")
        players.route("**/api/quiz/display", lambda r: r.abort())
        players.wait_for_selector("text=No contact")
        assert not players.is_visible("text=Unknown")
        players.unroute("**/api/quiz/display")
        players.wait_for_selector("text=Unknown")

        host.click("text=End quiz")
        players.wait_for_selector("text=Waiting for the quiz")
        host.wait_for_selector("text=Start quiz")
        assert quiz_app.orch.get_hitster_safe()
        assert quiz_app.screen.shown == "Film"
        storage = "JSON.stringify(localStorage) + JSON.stringify(sessionStorage) + document.title"
        stored = host.evaluate(storage) + players.evaluate(storage)
        assert "ZX" not in stored and "spelledare" not in stored
    finally:
        host.close()
        players.close()


def test_adding_a_second_esp32_display_asks_for_a_name(page, scratch_config_path):  # noqa: F811
    before = scratch_config_path.read_text()
    open_ui(page, "component/outputs.esp_display")
    assert page.locator("#instance-name").count() == 0
    page.locator("input[type=checkbox]").first.evaluate("el => el.checked || el.click()")
    page.evaluate("detailOutputsWorking[0].enabled = true")
    page.click("text=+ Add another")
    page.evaluate("detailOutputsWorking[1].enabled = true")

    page.click("#section-component button:has-text('Save')", force=True)
    page.wait_for_selector("text=needs a name", timeout=5000)
    assert scratch_config_path.read_text() == before
    # The refused save is a 400, which the browser logs by itself.
    page.console_errors[:] = [e for e in page.console_errors if "400" not in e]

    page.fill("#instance-name", "esp2")
    assert page.inner_text("#instance-tab-1") == "esp2"
    page.click("#section-component button:has-text('Save')", force=True)
    page.wait_for_timeout(800)
    saved = Config.load(scratch_config_path).outputs["esp_display"]
    assert [d.label for d in saved] == ["", "esp2"]
    assert page.console_errors == [], json.dumps(page.console_errors)


def test_old_tab_cannot_overwrite_newer_settings(page, scratch_config_path):  # noqa: F811
    page.on("dialog", lambda dialog: dialog.accept())
    open_ui(page, "component/outputs.esp_display")
    old_tab = page.context.browser.new_page()
    old_tab.on("dialog", lambda dialog: dialog.accept())
    old_tab.goto(f"{page.base_url}/config/#component/outputs.esp_display", wait_until="networkidle")

    def save(tab):
        # Twice in a row, as in a double click: must not count as outdated.
        tab.evaluate("saveDetailComponent(); saveDetailComponent()")
        tab.wait_for_function("!detailSaving")
        return tab.locator("#detail-save-status").inner_text()

    def edit(tab, theme):
        tab.evaluate(
            "t => { detailOutputsWorking[0].idle_clock_theme = t; hasUnsavedComponentEdits = true; }",
            theme,
        )

    def saved():
        config = yaml.safe_load(scratch_config_path.read_text(encoding="utf-8"))
        return config["outputs"]["esp_display"][0]["idle_clock_theme"]

    edit(page, "neon")
    assert save(page).startswith("Saved")
    assert save(page).startswith("Saved")

    edit(old_tab, "plain")
    assert "nothing was saved" in save(old_tab)
    assert saved() == "neon"
    old_tab.click("text=Load current settings")
    old_tab.wait_for_function("detailOutputsWorking[0].idle_clock_theme === 'neon'")
    edit(old_tab, "plain")
    assert save(old_tab).startswith("Saved")
    assert saved() == "plain"

    # Another page in the same tab always shows the file as it is now.
    open_ui(page, "advanced")
    page.wait_for_selector("#raw-yaml")
    scratch_config_path.write_text(
        scratch_config_path.read_text(encoding="utf-8") + "# by hand\n", encoding="utf-8"
    )
    page.click("text=Save raw YAML")
    page.click("#raw-status >> text=Load current settings")
    page.wait_for_function(
        "(document.getElementById('raw-yaml') || {value: ''}).value.includes('# by hand')"
    )
    page.click("text=Save raw YAML")
    page.wait_for_selector("#raw-status:has-text('Saved')")


def test_outdated_priority_list_is_refused(page, scratch_config_path):  # noqa: F811
    page.on("dialog", lambda dialog: dialog.accept())
    open_ui(page, "dashboard/pipeline")
    page.wait_for_selector("#priority-save-status", state="attached")
    page.evaluate("priorityRemove('general.priority', 'kodi')")
    config = yaml.safe_load(scratch_config_path.read_text(encoding="utf-8"))
    config["priority"] = ["kodi", "plex"]
    scratch_config_path.write_text(yaml.safe_dump(config), encoding="utf-8")

    page.evaluate("savePriorityLists()")
    page.click("#priority-save-status >> text=Load current settings")
    page.wait_for_function("priorityWorking['general.priority'].length === 2")
    page.evaluate("priorityMove('general.priority', 'plex', -1); savePriorityLists()")
    page.wait_for_function("!prioritySaving")
    config = yaml.safe_load(scratch_config_path.read_text(encoding="utf-8"))
    assert config["priority"] == ["plex", "kodi"]

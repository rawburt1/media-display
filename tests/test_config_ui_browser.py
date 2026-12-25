"""Config UI views that need a real browser (see test_config_ui_playwright_smoke
for the server and page fixtures, which skip without Playwright)."""

import base64
import io
import json

import pytest
from flask import Flask
from PIL import Image

from mediainfo.config import WebConfig
from mediainfo.outputs.web import WebOutput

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

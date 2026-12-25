"""Config UI views that need a real browser (see test_config_ui_playwright_smoke
for the server and page fixtures, which skip without Playwright)."""

import json

import pytest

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

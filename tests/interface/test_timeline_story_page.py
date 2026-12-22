"""
The timeline's story and its events' pictures and links (assets/timeline.js, kinds/timeline.py), in headless Chrome
with real clicks, keys and touch: an event's detail shows its picture and link; Story steps through the events one at
a time (the buttons, the arrows, Home / End), the axis follows (the event selected and scrolled into view), Escape
returns to it; on a phone the story covers the page as a dialog, a swipe goes to the next or the previous event, Tab
stays inside, and closing gives the focus back to the Story button. A reader's page loads no editor.
"""

from __future__ import annotations

import base64
import io

import pytest

from tests.support.applice_browser import BRIDGE, browser, render, watch_errors

playwright = pytest.importorskip("playwright.sync_api")

READER = BRIDGE.replace('role: "owner"', 'role: "viewer"')


def _png() -> str:
    image = pytest.importorskip("PIL.Image")
    out = io.BytesIO()
    image.new("RGB", (60, 40), (30, 120, 200)).save(out, "PNG")
    return "data:image/png;base64," + base64.b64encode(out.getvalue()).decode()


def _source() -> str:
    lines = ["# Space", "From rockets to the Moon"]
    for n in range(14):
        lines.append(f"{1950 + 2 * n} | Event {n} | What happened in {1950 + 2 * n}")
        if n == 3:
            lines += [f"![A rocket on its pad]({_png()})", "<https://www.example.org/event-3>"]
    return "\n".join(lines) + "\n"


def _swipe(page, selector: str, dx: float) -> None:
    box = page.locator(selector).bounding_box()
    cdp = page.context.new_cdp_session(page)
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 3
    cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x, "y": y}]})
    for step in range(1, 7):
        cdp.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [{"x": x + dx * step / 6, "y": y}]})
    cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})


def test_the_story_steps_through_the_events_and_the_axis_follows(tmp_path):
    index = render(tmp_path / "page", "timeline", {"timeline.md": _source()}, "Space")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page = chrome.new_page(locale="en-US", viewport={"width": 1280, "height": 860})
            errors = watch_errors(page)
            loaded = []
            page.on("request", lambda request: loaded.append(request.url))
            page.add_init_script(READER)
            page.goto(index.as_uri())
            page.locator(".tl-axis .tl-pt", has_text="Event 3").click()          # the detail: picture and link
            detail = page.locator(".tl-detail")
            assert detail.locator("img").get_attribute("alt") == "A rocket on its pad"
            assert detail.get_by_role("link").inner_text() == "example.org ↗"
            assert detail.get_by_role("link").get_attribute("rel") == "noopener noreferrer"
            page.get_by_role("button", name="Story").click()
            story = page.get_by_role("dialog", name="Story")
            assert story.locator("h2").inner_text() == "Event 3"                  # from the selected event
            assert story.locator(".tl-story-count").inner_text() == "4 / 14" and story.locator("img").count() == 1
            assert story.get_attribute("aria-modal") == "false" and detail.is_hidden()
            page.keyboard.press("ArrowRight")
            page.keyboard.press("ArrowRight")
            assert story.locator("h2").inner_text() == "Event 5"
            assert page.locator(".tl-axis .tl-pt.tl-on").inner_text().endswith("Event 5")
            story.get_by_role("button", name="Previous event").click()
            assert story.locator("h2").inner_text() == "Event 4"
            page.keyboard.press("End")
            assert story.locator(".tl-story-count").inner_text() == "14 / 14"
            assert story.get_by_role("button", name="Next event").is_disabled()
            last = page.locator(".tl-axis .tl-pt", has_text="Event 13")
            axis = page.locator(".tl-axis").bounding_box()
            box = last.bounding_box()
            assert axis["x"] <= box["x"] and box["x"] + box["width"] <= axis["x"] + axis["width"] + 1   # scrolled to it
            page.keyboard.press("Home")
            assert story.locator("h2").inner_text() == "Event 0"
            page.keyboard.press("Escape")
            assert page.locator(".tl-story").count() == 0
            focused = page.evaluate("() => document.activeElement.className + ' ' + document.activeElement.textContent")
            assert "tl-on" in focused and focused.endswith("Event 0")            # back on the event, selected
            assert not any("_build/" in url or "-edit." in url for url in loaded)   # no editor for a reader
            assert errors == []
        finally:
            chrome.close()


def test_on_a_phone_the_story_is_a_dialog_with_swipes(tmp_path):
    index = render(tmp_path / "page", "timeline", {"timeline.md": _source()}, "Space")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page = chrome.new_page(locale="en-US", viewport={"width": 390, "height": 800}, has_touch=True)
            errors = watch_errors(page)
            page.add_init_script(READER)
            page.goto(index.as_uri())
            page.get_by_role("button", name="Story").tap()
            story = page.get_by_role("dialog", name="Story")
            assert story.get_attribute("aria-modal") == "true"
            box = story.bounding_box()
            assert box["width"] == 390 and box["height"] == 800                    # it covers the page
            _swipe(page, ".tl-story-stage", -160)
            assert story.locator("h2").inner_text() == "Event 1"
            _swipe(page, ".tl-story-stage", -160)
            _swipe(page, ".tl-story-stage", 160)
            assert story.locator("h2").inner_text() == "Event 1"
            item = page.locator('.tl-ev[data-i="1"]').bounding_box()
            assert 0 <= item["y"] <= 800                                          # the list behind it scrolled there
            for _ in range(6):                                                    # Tab stays in the dialog
                page.keyboard.press("Tab")
                assert page.evaluate("() => !!document.activeElement.closest('.tl-story')")
            story.get_by_role("button", name="Close the story").tap()
            assert page.locator(".tl-story").count() == 0
            assert page.evaluate("() => document.activeElement.className") == "tl-story-open"
            assert errors == []
        finally:
            chrome.close()

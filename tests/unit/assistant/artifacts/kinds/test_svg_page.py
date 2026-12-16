"""
The svg kind's viewer driven with a real mouse, keyboard and touch in headless Chrome (assets/svg_view.js): the
drawing fitted at first, zoomed (buttons, + and -, Ctrl+wheel at the pointer, a pinch, a double-click), shown at 100%,
panned (a drag, the wheel, the arrow keys, one finger), its background switched (checkerboard, white, dark) and its size
shown, in light and dark, 1280 and 390 px wide; the drawing itself never changes, and a live version that changes it
in place (the morph of live_pages.MORPH_SCOPES) is followed.
"""

from __future__ import annotations

import pytest

from engine.assistant.artifacts.kinds import svg
from tests.support.applice_browser import browser, render, watch_errors

playwright = pytest.importorskip("playwright.sync_api")

DRAWING = ('<svg xmlns="http://www.w3.org/2000/svg" width="400" height="200" viewBox="0 0 400 200">'
           '<rect x="10" y="10" width="380" height="180" rx="20" fill="#2a78d6"/>'
           '<circle id="dot" cx="200" cy="100" r="40" fill="#fcc419"/></svg>')
ICON = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="M4 12h16" stroke="#000"/></svg>'


def _open(chrome, index, *, width=1280, height=800, context=None, dark=False):
    page = (context or chrome).new_page(**({} if context else {"viewport": {"width": width, "height": height},
                                                                "locale": "en-US"}))
    if dark:
        page.emulate_media(color_scheme="dark")
    errors = watch_errors(page)
    page.on("console", lambda message: errors.append(message.text) if message.type == "error" else None)
    page.goto(index.as_uri())
    page.wait_for_selector(".svg-view > svg")
    return page, errors


def _level(page) -> int:
    return int(page.locator(".svg-tools .zoom-level").inner_text().rstrip("%"))


def _drawn(page) -> dict:
    return page.locator(".svg-view > svg").bounding_box()


def _content(page) -> str:
    return page.evaluate("() => document.querySelector('.svg-view > svg').innerHTML")


def test_the_size_is_measured_from_width_height_units_or_the_view_box():
    def size(text):
        return svg.natural_size(svg.sanitize(text)[0])
    assert size(DRAWING) == (400, 200)
    assert size(ICON) == (24, 24)
    assert size('<svg xmlns="http://www.w3.org/2000/svg" width="1in" height="72pt"/>') == (96, 96)
    assert size('<svg xmlns="http://www.w3.org/2000/svg" width="100%" viewBox="0,0,30,10"/>') == (30, 10)
    assert size('<svg xmlns="http://www.w3.org/2000/svg"/>') is None
    page = svg.render_page({"image.svg": DRAWING}, "Card")
    assert 'data-width="400" data-height="200">400 × 200 px</span>' in page
    plain = svg.render_page({"image.svg": DRAWING}, "Card", for_export=True)
    assert "svg-tools" not in plain and "<script>" not in plain              # the mp4 recording: the drawing alone


def test_the_viewer_zooms_pans_and_fits_with_mouse_and_keys(tmp_path):
    index = render(tmp_path / "page", "svg", {"image.svg": DRAWING}, "Card")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page, errors = _open(chrome, index)
            original = _content(page)
            assert _level(page) == 100                         # it fits: a sized drawing is shown at its own size
            assert page.locator(".svg-size").inner_text() == "400 × 200 px"
            box, stage = _drawn(page), page.locator(".svg-viewer").bounding_box()
            assert box["width"] == pytest.approx(400) and box["height"] == pytest.approx(200)
            assert box["x"] + 200 == pytest.approx(stage["x"] + stage["width"] / 2, abs=1)

            page.locator('.svg-tools [data-action="zoom-in"]').click()
            assert _level(page) == 125
            page.keyboard.press("+")
            assert _level(page) == 156
            page.keyboard.press("-")
            page.keyboard.press("-")
            assert _level(page) == 100
            page.locator('.svg-tools [data-action="zoom-out"]').click()
            assert _level(page) == 80 and _drawn(page)["width"] == pytest.approx(320)

            # Ctrl+wheel zooms at the pointer: the point under it stays put
            dot = page.locator("#dot").bounding_box()
            cx, cy = dot["x"] + dot["width"] / 2, dot["y"] + dot["height"] / 2
            page.mouse.move(cx + 10, cy + 10)
            page.keyboard.down("Control")
            page.mouse.wheel(0, -200)
            page.keyboard.up("Control")
            assert _level(page) > 80
            after = page.locator("#dot").bounding_box()
            scale = after["width"] / dot["width"]
            assert after["x"] + after["width"] / 2 == pytest.approx(cx + 10 - 10 * scale, abs=1.5)

            # a drag pans; the wheel and the arrow keys too
            before = _drawn(page)
            page.mouse.move(200, 400)
            page.mouse.down()
            page.mouse.move(260, 440, steps=4)
            page.mouse.up()
            moved = _drawn(page)
            assert (moved["x"] - before["x"], moved["y"] - before["y"]) == (pytest.approx(60), pytest.approx(40))
            page.mouse.wheel(0, 100)
            assert _drawn(page)["y"] == pytest.approx(moved["y"] - 100)
            page.keyboard.press("ArrowLeft")
            assert _drawn(page)["x"] == pytest.approx(moved["x"] + 40)
            page.keyboard.press("Shift+ArrowUp")
            assert _drawn(page)["y"] == pytest.approx(moved["y"] - 100 + 200)

            page.keyboard.press("0")                            # fit again
            assert _level(page) == 100 and _drawn(page)["x"] == pytest.approx(box["x"], abs=1)
            page.keyboard.press("+")
            page.locator('.svg-tools [data-action="zoom-actual"]').click()   # the level button: 100%
            assert _level(page) == 100
            page.mouse.dblclick(cx, cy)                         # at 100% a double-click fits (here: 100% again)
            page.keyboard.press("+")
            page.keyboard.press("1")
            assert _level(page) == 100
            assert _content(page) == original and errors == []
        finally:
            chrome.close()


def test_a_drawing_without_a_size_fills_the_view_and_a_large_one_is_fitted(tmp_path):
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            index = render(tmp_path / "icon", "svg", {"image.svg": ICON}, "Icon")
            page, errors = _open(chrome, index)
            assert page.locator(".svg-size").inner_text() == "24 × 24 px"
            assert _level(page) > 1000                          # a bare viewBox: blown up to the view
            page.keyboard.press("1")
            assert _drawn(page)["width"] == pytest.approx(24)
            big = DRAWING.replace('width="400" height="200"', 'width="4000" height="2000"')
            index = render(tmp_path / "big", "svg", {"image.svg": big}, "Big")
            page, errors2 = _open(chrome, index)
            assert _level(page) < 40 and _drawn(page)["width"] <= 1280
            page.locator('.svg-tools [data-action="zoom-actual"]').click()
            assert _drawn(page)["width"] == pytest.approx(4000)
            page.locator('.svg-tools [data-action="fit"]').click()
            assert _drawn(page)["width"] <= 1280
            unsized = '<svg xmlns="http://www.w3.org/2000/svg"><rect width="50" height="50"/></svg>'
            index = render(tmp_path / "unsized", "svg", {"image.svg": unsized}, "Unsized")
            page, errors3 = _open(chrome, index)
            assert page.locator(".svg-size").inner_text() == "300 × 150 px"    # the browser's own default
            assert errors == errors2 == errors3 == []
        finally:
            chrome.close()


@pytest.mark.parametrize("dark", [False, True])
def test_the_background_switches_and_the_page_works_on_a_phone_with_fingers(tmp_path, dark):
    index = render(tmp_path / "page", "svg", {"image.svg": DRAWING}, "Card")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            context = chrome.new_context(viewport={"width": 390, "height": 800}, has_touch=True, locale="en-US")
            page, errors = _open(chrome, index, context=context, dark=dark)
            assert page.evaluate("() => document.documentElement.scrollWidth") <= 390
            assert page.locator(".svg-tools").bounding_box()["width"] <= 390
            assert _drawn(page)["width"] <= 390 and _level(page) < 100      # fitted to the phone
            frame = page.locator(".svg-frame")

            def look():
                return frame.evaluate("n => getComputedStyle(n).backgroundImage + '|' + getComputedStyle(n).backgroundColor")
            assert "conic-gradient" in look()
            assert page.locator('[data-action="bg-check"]').get_attribute("aria-pressed") == "true"
            page.locator('[data-action="bg-dark"]').tap()
            assert look() == "none|rgb(27, 27, 29)"
            assert page.locator('[data-action="bg-dark"]').get_attribute("aria-pressed") == "true"
            assert page.locator('[data-action="bg-check"]').get_attribute("aria-pressed") == "false"
            page.locator('[data-action="bg-white"]').tap()
            assert look() == "none|rgb(255, 255, 255)"

            cdp = context.new_cdp_session(page)

            def touch(kind, points):
                cdp.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": [
                    {"x": x, "y": y, "id": n} for n, (x, y) in enumerate(points)]})
            stage = page.locator(".svg-viewer").bounding_box()
            cy = stage["y"] + stage["height"] / 2
            before = _drawn(page)
            touch("touchStart", [(195, cy)])
            for step in range(1, 6):
                touch("touchMove", [(195 + step * 8, cy + step * 4)])
            touch("touchEnd", [])
            moved = _drawn(page)
            assert moved["x"] - before["x"] == pytest.approx(40, abs=1)
            assert moved["y"] - before["y"] == pytest.approx(20, abs=1)
            level = _level(page)
            touch("touchStart", [(150, cy), (240, cy)])
            for step in range(1, 6):
                touch("touchMove", [(150 - step * 12, cy), (240 + step * 12, cy)])
            touch("touchEnd", [])
            assert _level(page) > level
            assert errors == []
        finally:
            chrome.close()


def test_printing_shows_the_drawing_without_the_toolbar(tmp_path):
    index = render(tmp_path / "page", "svg", {"image.svg": DRAWING}, "Card")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page, errors = _open(chrome, index)
            page.keyboard.press("+")
            page.emulate_media(media="print")
            assert not page.locator(".svg-tools").is_visible()
            assert page.locator(".svg-frame").evaluate("n => getComputedStyle(n).transform") == "none"
            assert errors == []
        finally:
            chrome.close()


def test_a_live_version_morphed_in_place_is_followed(tmp_path):
    """The bridge's morph changes only the drawing's box (.svg-view, MORPH_SCOPES): the viewer keeps its own state
    (background, frame) and takes the new size."""
    from engine.assistant.artifacts.live_pages import MORPH_SCOPES
    from engine.assistant.artifacts.runtime.bridge_live import MORPH_SOURCE

    index = render(tmp_path / "page", "svg", {"image.svg": DRAWING}, "Card")
    newer = svg.render_page({"image.svg": DRAWING.replace('width="400" height="200"', 'width="200" height="300"')
                             .replace('cx="200"', 'cx="100"')}, "Card")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page, errors = _open(chrome, index)
            page.locator('[data-action="bg-dark"]').click()
            page.add_script_tag(content=MORPH_SOURCE)
            page.evaluate("""([html, scope]) => { const there = new DOMParser().parseFromString(html, "text/html");
                CarlEgidMorph.morphNode(document.querySelector(scope), there.querySelector(scope), {}); }""",
                          [newer, MORPH_SCOPES["svg"]])
            page.wait_for_function("() => document.querySelector('.svg-size').textContent === '200 × 300 px'")
            assert _drawn(page)["width"] == pytest.approx(200) and _drawn(page)["height"] == pytest.approx(300)
            assert page.locator(".svg-viewer").get_attribute("class") == "svg-viewer bg-dark"
            assert page.locator("#dot").get_attribute("cx") == "100" and errors == []
        finally:
            chrome.close()

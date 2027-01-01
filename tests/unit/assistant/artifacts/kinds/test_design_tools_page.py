"""
The design page's inspect, view and arrange tools driven with a real mouse, keyboard and touch in headless Chrome
(assets/design.js, design_view.js, design_inspect.js): the Inspect panel shows and edits the selected element's values
(one undo step per field) and copies its CSS; zoom and pan (keys, buttons, Ctrl+wheel, the wheel, Space+drag, two
fingers); several elements selected (Shift+click, a drag on empty space) aligned, distributed, grouped and ungrouped,
every step undoable; pictures placed from a file (the asset store, else carried in the design) and exported.
"""

from __future__ import annotations

import base64
import json
import re
import zipfile
from io import BytesIO

import pytest

from engine.assistant.artifacts import kinds
from tests.support.applice_browser import BRIDGE, browser, render, watch_errors

playwright = pytest.importorskip("playwright.sync_api")

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAYAAABytg0kAAAAFklEQVR4nGP8z8Dwn4GBgYGJAQoAAB0YAgF2ZhVuAAAAAElFTkSuQmCC")
FILES_ADD = """window.__added = []; window.carlegid.files = { add: function (file) { window.__added.push(file.name);
  return Promise.resolve({ id: "pic1", url: "/a/design1/_assets/pic1" }); } };"""
SOURCE = {"design.json": json.dumps({"width": 800, "height": 500, "tokens": {"colors": {"primary": "#ae5630"}},
                                     "shapes": [
    {"id": "box", "type": "rect", "x": 40, "y": 40, "w": 200, "h": 120, "fill": "{colors.primary}", "radius": 12},
    {"id": "dot", "type": "ellipse", "x": 300, "y": 220, "w": 100, "h": 100, "fill": "#1baf7a"},
    {"id": "bar", "type": "rect", "x": 600, "y": 300, "w": 120, "h": 60, "fill": "#2a78d6"},
    {"id": "title", "type": "text", "x": 300, "y": 60, "text": "Plant diary", "size": 40}]})}


def _open(chrome, index, *, width=1280, files=False, context=None, dark=False):
    page = (context or chrome).new_page(**({} if context else {"viewport": {"width": width, "height": 900},
                                                                "locale": "en-US"}))
    if dark:
        page.emulate_media(color_scheme="dark")
    errors = watch_errors(page)
    page.add_init_script(BRIDGE + (FILES_ADD if files else ""))
    page.goto(index.as_uri())
    page.wait_for_selector('.stage svg rect[data-id="box"]')
    return page, errors


def _shape(page, shape_id: str) -> dict:
    return page.evaluate("id => { const n = document.querySelector(`.stage svg [data-id='${id}']`);"
                         " return Object.fromEntries([...n.attributes].map(a => [a.name, a.value])); }", shape_id)


def _centre(page, shape_id):
    box = page.locator(f'.stage svg [data-id="{shape_id}"]').bounding_box()
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


def _saved(page) -> dict:
    count = page.evaluate("() => window.__published.length")
    page.locator('.toolbar [data-tool="save"]').click()
    page.wait_for_function("n => window.__published.length > n", arg=count, timeout=5000)
    return {s["id"]: s for s in json.loads(page.evaluate("() => window.__published.at(-1).files['design.json']"))["shapes"]}


def _field(page, name):
    return page.locator(f'aside.inspect [data-field="{name}"]')


def _viewbox(page) -> list[float]:
    return [float(n) for n in page.locator(".stage svg").get_attribute("viewBox").split()]


def test_the_inspect_panel_shows_edits_and_copies_the_css(tmp_path):
    index = render(tmp_path / "page", "design", SOURCE, "Plant")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            context = chrome.new_context(viewport={"width": 1280, "height": 900}, locale="en-US")
            context.grant_permissions(["clipboard-read", "clipboard-write"])
            page, errors = _open(chrome, index, context=context)
            panel = page.locator("aside.inspect")
            assert panel.is_visible() and page.locator(".in-title").inner_text() == "Canvas"
            assert _field(page, "canvas-w").input_value() == "800"
            page.mouse.click(*_centre(page, "box"))
            assert page.locator(".in-title").inner_text() == "Rectangle"
            assert [_field(page, f).input_value() for f in ("x", "y", "w", "h", "radius", "opacity")] == \
                ["40", "40", "200", "120", "12", "100"]
            assert _field(page, "fill").input_value() == "#ae5630"
            assert page.locator('[data-token-of="fill"]').inner_text() == "{colors.primary}"

            _field(page, "w").fill("300")                                      # typed: one step
            assert _shape(page, "box")["width"] == "300"
            _field(page, "fill").fill("#123456")
            _field(page, "fill").press("Enter")
            assert _shape(page, "box")["fill"] == "#123456"
            assert page.locator('[data-token-of="fill"]').inner_text() == ""   # its own colour now
            _field(page, "opacity").fill("50")
            assert _shape(page, "box")["opacity"] == "0.5"
            _field(page, "fill").fill("not a colour")
            _field(page, "fill").press("Enter")
            assert "in-bad" in _field(page, "fill").get_attribute("class")
            assert _shape(page, "box")["fill"] == "#123456"

            page.locator('[data-inspect="copy"]').click()
            copied = page.evaluate("() => navigator.clipboard.readText()")
            assert "width: 300px;" in copied and "background: #123456;" in copied and "opacity: 0.5;" in copied
            assert "border-radius: 12px;" in copied
            saved = _saved(page)
            assert saved["box"]["fill"] == "#123456" and saved["box"]["w"] == 300 and saved["box"]["opacity"] == 0.5

            undo = page.locator('.toolbar [data-tool="undo"]')
            undo.click()                                                       # the opacity
            assert "opacity" not in _shape(page, "box")
            undo.click()                                                       # the fill
            assert _shape(page, "box")["fill"] == "#ae5630"
            undo.click()                                                       # the width, typed as one step
            assert _shape(page, "box")["width"] == "200" and undo.is_disabled()
            assert errors == []
        finally:
            chrome.close()


def test_zoom_and_pan_move_the_view_not_the_design(tmp_path):
    index = render(tmp_path / "page", "design", SOURCE, "Plant")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page, errors = _open(chrome, index)
            level = page.locator(".design-bar .zoom-level")
            fitted = level.inner_text()
            page.keyboard.press("=")
            assert int(level.inner_text().rstrip("%")) > int(fitted.rstrip("%"))
            page.keyboard.press("Shift+Digit0")
            assert level.inner_text() == "100%"
            page.keyboard.press("-")
            assert level.inner_text() == "80%"
            page.keyboard.press("Digit0")
            assert level.inner_text() == fitted
            page.locator('.toolbar [data-tool="zoom-in"]').click()
            page.locator('.toolbar [data-tool="zoom-reset"]').click()
            assert level.inner_text() == "100%"
            page.locator('.toolbar [data-tool="fit"]').click()
            assert level.inner_text() == fitted

            x, y = _centre(page, "dot")
            page.mouse.move(x, y)
            page.keyboard.down("Control")
            page.mouse.wheel(0, -300)                                          # Ctrl+wheel (a pinch): zoom here
            page.keyboard.up("Control")
            assert int(level.inner_text().rstrip("%")) > int(fitted.rstrip("%"))
            assert abs(_centre(page, "dot")[0] - x) < 2                        # the point under the pointer stays
            before = _viewbox(page)
            page.mouse.wheel(0, 120)                                           # the wheel pans
            assert _viewbox(page)[1] > before[1]

            before = _viewbox(page)
            page.keyboard.down(" ")                                            # Space+drag pans, the shape stays
            x, y = _centre(page, "dot")
            page.mouse.move(x, y)
            page.mouse.down()
            page.mouse.move(x + 80, y + 40, steps=5)
            page.mouse.up()
            page.keyboard.up(" ")
            assert _viewbox(page)[0] < before[0] and _shape(page, "dot")["cx"] == "350"
            page.mouse.move(x, y)
            page.mouse.down(button="middle")                                   # so does the middle button
            page.mouse.move(x - 50, y, steps=4)
            page.mouse.up(button="middle")
            assert _shape(page, "dot")["cx"] == "350" and page.locator('[data-tool="undo"]').is_disabled()
            assert errors == []
        finally:
            chrome.close()


def test_several_elements_align_distribute_and_group(tmp_path):
    index = render(tmp_path / "page", "design", SOURCE, "Plant")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page, errors = _open(chrome, index)
            page.mouse.click(*_centre(page, "box"))
            page.keyboard.down("Shift")
            page.mouse.click(*_centre(page, "bar"))
            page.keyboard.up("Shift")
            assert page.locator(".in-title").inner_text() == "2 selected"
            page.locator('[data-align="left"]').click()
            assert _shape(page, "bar")["x"] == "40" and _shape(page, "box")["x"] == "40"
            page.locator('[data-align="bottom"]').click()
            assert float(_shape(page, "box")["y"]) + 120 == float(_shape(page, "bar")["y"]) + 60 == 360

            page.keyboard.press("Escape")
            stage = page.locator(".stage svg").bounding_box()                  # a drag on empty space: every one
            page.mouse.move(stage["x"] + 4, stage["y"] + 4)
            page.mouse.down()
            page.mouse.move(stage["x"] + stage["width"] - 4, stage["y"] + stage["height"] - 4, steps=6)
            page.mouse.up()
            assert page.locator(".in-title").inner_text() == "4 selected"
            page.locator('[data-align="dist-h"]').click()
            saved = _saved(page)
            boxes = sorted((s["x"], s["x"] + s["w"]) for s in saved.values() if s["type"] != "text")
            text = saved["title"]
            spans = sorted(boxes + [(text["x"], text["x"] + text["w"])])
            gaps = [round(b[0] - a[1], 1) for a, b in zip(spans, spans[1:])]
            assert max(gaps) - min(gaps) < 1.5                                 # equal gaps

            page.keyboard.press("Escape")
            page.mouse.click(*_centre(page, "box"))
            page.keyboard.down("Shift")
            page.mouse.click(*_centre(page, "dot"))
            page.keyboard.up("Shift")
            page.keyboard.press("Control+g")
            page.keyboard.press("Escape")
            page.mouse.click(*_centre(page, "dot"))                            # one member selects the group
            assert page.locator(".in-title").inner_text() == "2 selected"
            box_x, dot_x = float(_shape(page, "box")["x"]), float(_shape(page, "dot")["cx"])
            x, y = _centre(page, "dot")
            page.mouse.move(x, y)
            page.mouse.down()
            page.mouse.move(x + 60, y, steps=5)
            page.mouse.up()
            assert float(_shape(page, "box")["x"]) > box_x + 20 and float(_shape(page, "dot")["cx"]) > dot_x + 20
            saved = _saved(page)
            assert saved["box"]["group"] == saved["dot"]["group"] and "group" not in saved["bar"]
            page.keyboard.press("Control+Shift+g")
            assert "group" not in _saved(page)["box"]

            undo = page.locator('.toolbar [data-tool="undo"]')
            for _ in range(5):                                                 # ungroup, move, group, distribute,
                undo.click()                                                   # align bottom
            assert float(_shape(page, "box")["y"]) == 40 and _shape(page, "bar")["x"] == "40"
            undo.click()                                                       # align left
            assert _shape(page, "bar")["x"] == "600" and undo.is_disabled()
            assert errors == []
        finally:
            chrome.close()


def test_pictures_are_placed_saved_and_exported(tmp_path):
    index = render(tmp_path / "page", "design", SOURCE, "Plant")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page, errors = _open(chrome, index, files=True)
            with page.expect_file_chooser() as chooser:
                page.locator('.toolbar [data-tool="image"]').click()
            chooser.value.set_files({"name": "leaf.png", "mimeType": "image/png", "buffer": PNG})
            page.wait_for_selector(".stage svg image[data-id]")
            picture = next(s for s in _saved(page).values() if s["type"] == "image")
            assert picture["src"] == "/a/design1/_assets/pic1" and page.evaluate("() => window.__added") == ["leaf.png"]
            assert page.locator(".in-title").inner_text() == "Picture"
            page.keyboard.press("Control+z")
            assert page.locator(".stage svg image[data-id]").count() == 0
            assert errors == []
            page.close()

            plain, plain_errors = _open(chrome, index)                         # no asset store: carried
            plain.locator(".design-file").set_input_files({"name": "leaf.png", "mimeType": "image/png", "buffer": PNG})
            plain.wait_for_selector(".stage svg image[data-id]")
            picture = next(s for s in _saved(plain).values() if s["type"] == "image")
            assert picture["src"].startswith("data:image/png;base64,")
            assert plain_errors == []
        finally:
            chrome.close()

    asset = {"design.json": json.dumps({"shapes": [
        {"id": "p", "type": "image", "x": 0, "y": 0, "w": 50, "h": 50, "src": "/a/design1/_assets/pic1", "opacity": 0.5},
        {"id": "bad", "type": "image", "x": 0, "y": 0, "w": 5, "h": 5, "src": "javascript:alert(1)"}]}),
        "_assets/pic1": PNG}
    data = "data:image/png;base64," + base64.b64encode(PNG).decode()
    drawn = kinds.export("design", "svg", asset, "Plant").content.decode()
    assert drawn.count("<image ") == 1 and f'href="{data}"' in drawn and 'opacity="0.5"' in drawn
    archive = zipfile.ZipFile(BytesIO(kinds.export("design", "zip", asset, "Plant").content))
    assert data in archive.read("design.svg").decode() and data in archive.read("index.html").decode()
    assert "/a/design1/_assets/pic1" in archive.read("design.json").decode()          # the source keeps its address
    assert re.search(r'"src":\s*"data:image/png', kinds.export("design", "html", asset, "Plant").content.decode())


@pytest.mark.parametrize("dark", [False, True])
def test_a_phone_wide_design_pinches_and_drags_with_fingers(tmp_path, dark):
    index = render(tmp_path / "page", "design", SOURCE, "Plant")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            context = chrome.new_context(viewport={"width": 390, "height": 800}, has_touch=True, locale="en-US")
            page, errors = _open(chrome, index, context=context, dark=dark)
            assert page.evaluate("() => document.documentElement.scrollWidth") <= 390
            assert not page.locator("aside.inspect").is_visible()             # a phone: the panel on demand
            page.locator('.toolbar [data-tool="inspect"]').click()
            assert page.locator("aside.inspect").is_visible()
            page.locator('.toolbar [data-tool="inspect"]').click()
            cdp = context.new_cdp_session(page)

            def touch(kind, points):
                cdp.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": [
                    {"x": x, "y": y, "id": n} for n, (x, y) in enumerate(points)]})
            x, y = _centre(page, "box")
            touch("touchStart", [(x, y)])
            for step in range(1, 6):
                touch("touchMove", [(x + step * 6, y)])
            touch("touchEnd", [])
            assert float(_shape(page, "box")["x"]) > 45

            level = page.locator(".design-bar .zoom-level")
            before = int(level.inner_text().rstrip("%"))
            stage = page.locator(".stage").bounding_box()
            cy = stage["y"] + stage["height"] / 2
            touch("touchStart", [(150, cy), (240, cy)])
            for step in range(1, 6):
                touch("touchMove", [(150 - step * 12, cy), (240 + step * 12, cy)])
            touch("touchEnd", [])
            assert int(level.inner_text().rstrip("%")) > before
            assert errors == []
        finally:
            chrome.close()

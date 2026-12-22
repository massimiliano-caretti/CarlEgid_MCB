"""
The whiteboard's editing tools driven with a real mouse, keyboard and touch in headless Chrome (assets/board.js,
board_tools.js, board_draw.js): copy / cut / paste / duplicate (also from one whiteboard to another through the system
clipboard), several items selected and moved or deleted at once, the Style panel's stroke and fill, arrows nudging the
selection as one undo step, arrows attached to shapes, pictures (picked, dropped, pasted; kept in the asset store or
carried in the board), zoom to 100% / to fit, the shortcuts panel, two-finger pinch, and a drag on a board of 1,000
items that redraws only what moves.
"""

from __future__ import annotations

import base64
import json
import random

import pytest

from tests.support.applice_browser import BRIDGE, browser, render, watch_errors

playwright = pytest.importorskip("playwright.sync_api")

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAYAAABytg0kAAAAFklEQVR4nGP8z8Dwn4GBgYGJAQoAAB0YAgF2ZhVuAAAAAElFTkSuQmCC")
FILES_ADD = """window.__added = []; window.carlegid.files = { add: function (file) { window.__added.push(file.name);
  return Promise.resolve({ id: "pic1", url: "/a/board1/_assets/pic" + window.__added.length }); } };"""
SHAPES = {"board.json": json.dumps({"items": [
    {"id": "a", "type": "rect", "x": 0, "y": 0, "w": 200, "h": 120, "fill": "#228be659"},
    {"id": "b", "type": "ellipse", "x": 400, "y": 0, "w": 160, "h": 120, "fill": "#40c05759"},
    {"id": "n", "type": "note", "x": 0, "y": 300, "w": 200, "h": 160, "text": "Seeds"}]})}


def _open(chrome, index, *, files=False, width=1280, context=None, dark=False):
    page = (context or chrome).new_page(**({} if context else {"viewport": {"width": width, "height": 800}}))
    if dark:
        page.emulate_media(color_scheme="dark")
    errors = watch_errors(page)
    page.add_init_script(BRIDGE + (FILES_ADD if files else ""))
    page.goto(index.as_uri())
    page.wait_for_selector(".board-svg")
    return page, errors


def _items(page) -> list[dict]:
    return page.evaluate("() => { const out = []; document.querySelectorAll('.board-svg [data-id]').forEach(n => "
                         "out.push(n.getAttribute('data-id'))); return out; }")


def _saved(page) -> list[dict]:
    count = page.evaluate("() => window.__published.length")
    page.keyboard.press("Control+s")
    page.wait_for_function("n => window.__published.length > n", arg=count, timeout=5000)
    return json.loads(page.evaluate("() => window.__published.at(-1).files['board.json']"))["items"]


def _centre(page, item_id):
    box = page.locator(f'.board-svg [data-id="{item_id}"]').bounding_box()
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


def _edge(page, item_id):
    box = page.locator(f'.board-svg [data-id="{item_id}"]').bounding_box()
    return box["x"] + 4, box["y"] + box["height"] / 2


def _drag(page, start, end, steps=8):
    page.mouse.move(*start)
    page.mouse.down()
    page.mouse.move(*end, steps=steps)
    page.mouse.up()


def test_copy_cut_paste_and_duplicate_also_between_two_boards(tmp_path):
    one = render(tmp_path / "one", "whiteboard", SHAPES, "One")
    two = render(tmp_path / "two", "whiteboard", {"board.json": json.dumps({"items": []})}, "Two")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            context = chrome.new_context(viewport={"width": 1280, "height": 800})
            context.grant_permissions(["clipboard-read", "clipboard-write"])
            page, errors = _open(chrome, one, context=context)
            page.mouse.click(*_centre(page, "a"))
            page.keyboard.press("Control+c")
            page.keyboard.press("Control+v")
            page.keyboard.press("Control+v")
            saved = _saved(page)
            rects = [item for item in saved if item["type"] == "rect"]
            assert [(r["x"], r["y"]) for r in rects] == [(0, 0), (20, 20), (40, 40)]    # each paste 20 px further
            assert len({r["id"] for r in rects}) == 3 and all(r["fill"] == "#228be659" for r in rects)

            page.keyboard.press("Control+d")                                   # the last paste, duplicated
            assert len(_items(page)) == 6
            page.keyboard.press("Control+x")
            assert len(_items(page)) == 5
            page.keyboard.press("Control+z")                                   # the cut undone
            assert len(_items(page)) == 6
            page.keyboard.press("Control+z")                                   # then the duplicate
            assert len(_items(page)) == 5
            page.keyboard.press("Control+z")
            page.keyboard.press("Control+z")
            assert _items(page) == ["a", "b", "n"]

            page.locator('[data-act="tool-select"]').click()
            page.mouse.click(*_centre(page, "b"))
            page.locator('[data-act="copy"]').click()                          # the toolbar's buttons (touch)
            other, other_errors = _open(chrome, two, context=context)
            other.locator("main.board").click(position={"x": 640, "y": 400})
            other.keyboard.press("Control+v")                                  # another whiteboard: the system clipboard
            pasted = _saved(other)
            assert [item["type"] for item in pasted] == ["ellipse"] and pasted[0]["fill"] == "#40c05759"
            other.locator('[data-act="paste"]').click()
            other.wait_for_function("() => document.querySelectorAll('.board-svg [data-id]').length === 2")
            assert errors == [] and other_errors == []
        finally:
            chrome.close()


def test_several_items_move_and_go_together_and_style_applies(tmp_path):
    index = render(tmp_path / "page", "whiteboard", SHAPES, "Board")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page, errors = _open(chrome, index)
            page.mouse.click(*_centre(page, "a"))
            page.keyboard.down("Shift")
            page.mouse.click(*_centre(page, "b"))                              # Shift+click adds
            page.keyboard.up("Shift")
            ax, ay = _centre(page, "a")
            _drag(page, (ax, ay), (ax + 60, ay + 30))
            saved = {item["id"]: item for item in _saved(page)}
            assert saved["a"]["x"] > 20 and saved["b"]["x"] > 420 and saved["n"]["x"] == 0
            assert saved["a"]["x"] - 0 == pytest.approx(saved["b"]["x"] - 400, abs=0.2)

            page.locator('[data-act="style"]').click()                         # fill and stroke for both
            page.locator('.board-style [data-fill="#fa525259"]').click()
            page.locator('.board-style [data-stroke="#1971c2"]').click()
            page.locator('[data-act="width"]').select_option("8")
            saved = {item["id"]: item for item in _saved(page)}
            assert saved["a"]["fill"] == saved["b"]["fill"] == "#fa525259"
            assert saved["a"]["color"] == saved["b"]["color"] == "#1971c2" and saved["a"]["width"] == 8
            page.keyboard.press("Escape")

            box = page.locator("main.board").bounding_box()                    # a drag on empty space: by area
            _drag(page, (box["x"] + 5, box["y"] + 5), (box["x"] + box["width"] - 5, box["y"] + box["height"] - 5))
            page.keyboard.press("Delete")
            assert _items(page) == []
            page.keyboard.press("Control+z")
            assert sorted(_items(page)) == ["a", "b", "n"]
            assert errors == []
        finally:
            chrome.close()


def test_arrows_nudge_as_one_undo_step(tmp_path):
    index = render(tmp_path / "page", "whiteboard", SHAPES, "Board")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page, errors = _open(chrome, index)
            page.mouse.click(*_centre(page, "n"))
            for _ in range(3):
                page.keyboard.press("ArrowRight")
            page.keyboard.press("Shift+ArrowDown")
            note = next(item for item in _saved(page) if item["id"] == "n")
            assert (note["x"], note["y"]) == (3, 310)
            page.keyboard.press("Control+z")                                   # the whole run at once
            note = next(item for item in _saved(page) if item["id"] == "n")
            assert (note["x"], note["y"]) == (0, 300)
            assert page.locator('[data-act="undo"]').is_disabled()
            assert errors == []
        finally:
            chrome.close()


def test_an_arrow_drawn_between_shapes_follows_them(tmp_path):
    index = render(tmp_path / "page", "whiteboard", SHAPES, "Board")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page, errors = _open(chrome, index)
            page.keyboard.press("a")
            _drag(page, _centre(page, "a"), _centre(page, "b"))
            arrow = next(item for item in _saved(page) if item["type"] == "arrow")
            assert arrow["from"] == "a" and arrow["to"] == "b"
            assert 200 <= arrow["points"][0][0] <= 210 and 390 <= arrow["points"][1][0] <= 400   # on the outlines
            page.keyboard.press("v")
            bx, by = _centre(page, "b")
            _drag(page, (bx, by), (bx + 40, by + 200))                         # the shape moves: the end follows
            arrow = next(item for item in _saved(page) if item["type"] == "arrow")
            assert arrow["to"] == "b" and arrow["points"][1][1] > 100
            page.keyboard.press("Control+z")
            arrow = next(item for item in _saved(page) if item["type"] == "arrow")
            assert arrow["points"][1][1] < 100
            assert errors == []
        finally:
            chrome.close()


def test_pictures_are_picked_dropped_and_pasted(tmp_path):
    index = render(tmp_path / "page", "whiteboard", {"board.json": json.dumps({"items": []})}, "Board")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page, errors = _open(chrome, index, files=True)
            with page.expect_file_chooser() as chooser:
                page.locator('[data-act="image"]').click()
            chooser.value.set_files({"name": "leaf.png", "mimeType": "image/png", "buffer": PNG})
            page.wait_for_function("() => document.querySelectorAll('.board-svg image').length === 1")
            assert page.evaluate("() => window.__added") == ["leaf.png"]       # into the asset store
            page.evaluate("""b64 => { const bytes = Uint8Array.from(atob(b64), c => c.charCodeAt(0));
              const data = new DataTransfer(); data.items.add(new File([bytes], 'drop.png', { type: 'image/png' }));
              const stage = document.querySelector('main.board');
              stage.dispatchEvent(new DragEvent('drop', { dataTransfer: data, clientX: 300, clientY: 300, bubbles: true, cancelable: true }));
              document.dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true })); }""",
                          base64.b64encode(PNG).decode())
            page.wait_for_function("() => document.querySelectorAll('.board-svg image').length === 3")
            images = [item for item in _saved(page) if item["type"] == "image"]
            assert [item["src"] for item in images] == [f"/a/board1/_assets/pic{n}" for n in (1, 2, 3)]
            assert errors == []
            page.close()

            plain, plain_errors = _open(chrome, index)                         # no asset store: carried in the board
            plain.mouse.click(640, 400)
            plain.evaluate("() => { window.__picks = 0; document.querySelector('.board-file')"
                           ".addEventListener('click', () => { window.__picks += 1; }); }")
            plain.keyboard.press("i")                                          # the key opens the file picker
            plain.wait_for_function("() => window.__picks === 1")
            plain.locator(".board-file").set_input_files({"name": "leaf.png", "mimeType": "image/png", "buffer": PNG})
            plain.wait_for_function("() => document.querySelectorAll('.board-svg image').length === 1")
            image = _saved(plain)[0]
            assert image["src"].startswith("data:image/png;base64,") and image["w"] == image["h"] == 8
            assert plain_errors == []
        finally:
            chrome.close()


def test_zoom_reset_fit_and_the_shortcuts_panel(tmp_path):
    index = render(tmp_path / "page", "whiteboard", SHAPES, "Board")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page, errors = _open(chrome, index)
            level = page.locator(".zoom-level")
            page.locator('[data-act="zoom-reset"]').click()
            assert level.inner_text() == "100%"
            page.keyboard.press("+")
            assert level.inner_text() == "125%"
            page.keyboard.press("Shift+Digit0")
            assert level.inner_text() == "100%"
            page.keyboard.press("Shift+Digit1")                               # fit: every item in view
            box = page.locator("main.board").bounding_box()
            for item in ("a", "b", "n"):
                x, y = _centre(page, item)
                assert box["x"] < x < box["x"] + box["width"] and box["y"] < y < box["y"] + box["height"]
            page.keyboard.press("?")
            panel = page.locator(".board-help")
            assert panel.is_visible() and "Ctrl+D" in panel.inner_text()
            page.keyboard.press("Escape")
            assert not panel.is_visible()
            page.locator('[data-act="help"]').click()
            assert panel.is_visible()
            page.locator('[data-act="help-close"]').click()
            assert not panel.is_visible()
            assert errors == []
        finally:
            chrome.close()


@pytest.mark.parametrize("dark", [False, True])
def test_a_phone_wide_board_pinches_and_drags_with_fingers(tmp_path, dark):
    index = render(tmp_path / "page", "whiteboard", SHAPES, "Board")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            context = chrome.new_context(viewport={"width": 390, "height": 760}, has_touch=True)
            page, errors = _open(chrome, index, context=context, dark=dark)
            assert page.evaluate("() => document.documentElement.scrollWidth") <= 390
            cdp = context.new_cdp_session(page)

            def touch(kind, points):
                cdp.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": [
                    {"x": x, "y": y, "id": n} for n, (x, y) in enumerate(points)]})
            x, y = _centre(page, "n")
            touch("touchStart", [(x, y)])
            for step in range(1, 6):
                touch("touchMove", [(x + step * 6, y)])
            touch("touchEnd", [])
            note = next(item for item in _saved(page) if item["id"] == "n")
            assert note["x"] > 5 and note["y"] == 300

            level = page.locator(".zoom-level")
            before = int(level.inner_text().rstrip("%"))
            touch("touchStart", [(150, 500), (240, 500)])
            for step in range(1, 6):
                touch("touchMove", [(150 - step * 12, 500), (240 + step * 12, 500)])
            touch("touchEnd", [])
            assert int(level.inner_text().rstrip("%")) > before                # two fingers apart: zoomed in
            assert sorted(_items(page)) == ["a", "b", "n"]                      # nothing drawn, nothing moved
            if dark:
                ink = page.evaluate("() => getComputedStyle(document.querySelector('.board-svg [data-id=a] rect')).stroke")
                assert ink == "rgb(236, 232, 224)"                             # the default ink, light on dark
            assert errors == []
        finally:
            chrome.close()


def _many(count: int) -> dict:
    random.seed(7)
    items = []
    for n in range(count):
        x, y = random.uniform(-2000, 2000), random.uniform(-1500, 1500)
        kind = ("rect", "ellipse", "pen", "note", "text", "arrow")[n % 6]
        if kind == "pen":
            items.append({"id": f"i{n}", "type": "pen", "points": [[x + j * 4, y + j % 5 * 3] for j in range(30)]})
        elif kind == "arrow":
            items.append({"id": f"i{n}", "type": "arrow", "points": [[x, y], [x + 90, y + 30]]})
        else:
            items.append({"id": f"i{n}", "type": kind, "x": x, "y": y, "w": 80, "h": 60, "text": f"item {n}"})
    items.append({"id": "target", "type": "rect", "x": 0, "y": 0, "w": 200, "h": 150, "fill": "#228be659"})
    return {"board.json": json.dumps({"items": items})}


def test_a_drag_on_a_board_of_a_thousand_items_redraws_only_what_moves(tmp_path):
    index = render(tmp_path / "page", "whiteboard", _many(1000), "Board")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page, errors = _open(chrome, index)
            page.evaluate("""() => { window.__h = []; let t0 = 0;
              window.addEventListener('pointermove', () => { t0 = performance.now(); }, true);
              document.addEventListener('pointermove', () => { window.__h.push(performance.now() - t0); }); }""")
            page.keyboard.press("Shift+Digit1")                               # fit: all 1,000 items in view
            x, y = _centre(page, "target")
            _drag(page, (x, y), (x + 120, y + 80), steps=30)
            spent = page.evaluate("() => window.__h")
            assert len(spent) >= 30
            assert sum(spent) / len(spent) < 5                                 # was about 22 ms: a full redraw
            target = next(item for item in _saved(page) if item["id"] == "target")
            assert target["x"] > 20
            assert errors == []
        finally:
            chrome.close()

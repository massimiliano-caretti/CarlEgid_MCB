"""
A label inside a rectangle or an ellipse, as in Excalidraw, driven with a real mouse and keyboard in headless Chrome
(assets/board.js, board_draw.js): a double-click on the shape (inside it, even with no fill) or Enter on the selected
shape opens an editor centred on it; the label is drawn centred, wrapped to the shape (an ellipse's inscribed
rectangle) in the ink (the theme's: it reads on every fill, in both themes), moves and is wrapped again with the shape, makes a short shape taller, comes and goes with undo / redo and
is saved in board.json; the svg / png exports draw it, board.txt's "box:" lines make it and the turn note's view reads it.
"""

from __future__ import annotations

import json

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.edits import board_ops
from engine.assistant.artifacts.kinds import board_text, whiteboard
from tests.support.applice_browser import BRIDGE, browser, render, watch_errors

playwright = pytest.importorskip("playwright.sync_api")

BOARD = {"board.json": json.dumps({"items": [
    {"id": "r", "type": "rect", "x": 0, "y": 0, "w": 240, "h": 120},
    {"id": "e", "type": "ellipse", "x": 420, "y": 0, "w": 220, "h": 140, "fill": "#40c05759"},
    {"id": "go", "type": "arrow", "points": [[240, 60], [420, 70]], "from": "r", "to": "e"}]})}
LONG = "Launch the new website on Monday morning"


def _open(chrome, index, dark=False):
    page = chrome.new_page(viewport={"width": 1280, "height": 800}, color_scheme="dark" if dark else "light")
    errors = watch_errors(page)
    page.add_init_script(BRIDGE)
    page.goto(index.as_uri())
    page.wait_for_selector(".board-svg")
    return page, errors


def _box(page, selector):
    return page.locator(selector).bounding_box()


def _label(page, item_id) -> dict:
    """The label's lines and its box, with its shape's box (screen px)."""
    return page.evaluate("""(id) => {
      const g = document.querySelector(`.board-svg [data-id="${id}"]`), text = g.querySelector('.shape-label');
      const shape = g.querySelector('rect, ellipse').getBoundingClientRect();
      if (!text) return { lines: [], shape: [shape.left, shape.top, shape.right, shape.bottom] };
      const r = text.getBoundingClientRect();
      return { lines: [...text.querySelectorAll('tspan')].map(t => t.textContent), box: [r.left, r.top, r.right, r.bottom],
               shape: [shape.left, shape.top, shape.right, shape.bottom], fill: getComputedStyle(text).fill };
    }""", item_id)


def _inside_and_centred(found, slack=3.0):
    (l, t, r, b), (sl, st, sr, sb) = found["box"], found["shape"]
    assert sl <= l and r <= sr and st <= t and b <= sb, found
    assert abs((l + r) / 2 - (sl + sr) / 2) <= slack, found                # centred across
    assert abs((t + b) / 2 - (st + sb) / 2) <= slack + 3, found            # and down (a font's ascent and descent)


def _saved(page) -> list[dict]:
    count = page.evaluate("() => window.__published.length")
    page.keyboard.press("Control+s")
    page.wait_for_function("n => window.__published.length > n", arg=count, timeout=5000)
    return json.loads(page.evaluate("() => window.__published.at(-1).files['board.json']"))["items"]


def test_a_double_click_writes_a_centred_label_that_stays_with_its_shape(tmp_path):
    index = render(tmp_path / "page", "whiteboard", BOARD, "Board")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page, errors = _open(chrome, index)
            rect = _box(page, '.board-svg [data-id="r"] rect')
            middle = (rect["x"] + rect["width"] / 2, rect["y"] + rect["height"] / 2)
            page.mouse.dblclick(*middle)                         # inside a shape with no fill
            editor = page.locator("textarea.board-editor.on-shape")
            editor.wait_for(timeout=3000)
            area = editor.bounding_box()
            assert abs(area["x"] + area["width"] / 2 - middle[0]) < 2 and abs(area["y"] + area["height"] / 2 - middle[1]) < 2
            page.keyboard.type(LONG)                             # r, e, a... are tool shortcuts: not while writing
            page.keyboard.press("Escape")
            assert editor.count() == 0
            found = _label(page, "r")
            assert len(found["lines"]) >= 2 and " ".join(found["lines"]) == LONG, found
            _inside_and_centred(found)
            assert page.locator(".board-svg [data-id]").count() == 3           # no text item of its own

            page.mouse.move(*middle)                             # moved by its label: the shape and the label go
            page.mouse.down()
            page.mouse.move(middle[0] + 30, middle[1] + 200, steps=6)
            page.mouse.up()
            _inside_and_centred(_label(page, "r"))
            assert _box(page, '.board-svg [data-id="r"] rect')["y"] > rect["y"] + 150

            handle = _box(page, ".overlay .handle")              # narrower: more lines, still inside
            page.mouse.move(handle["x"] + 4, handle["y"] + 4)
            page.mouse.down()
            page.mouse.move(handle["x"] - 200, handle["y"] + 4, steps=6)
            page.mouse.up()
            narrow = _label(page, "r")
            assert len(narrow["lines"]) > len(found["lines"]), (narrow, found)
            _inside_and_centred(narrow)                          # the shape grew to hold them

            saved = {item["id"]: item for item in _saved(page)}
            assert saved["r"]["text"] == LONG and saved["r"]["size"] == 20
            assert saved["r"]["h"] >= board_text.label_height(saved["r"]) - 0.1
            assert saved["go"].get("from") == "r"                 # the arrow still attached
            assert "text" not in saved["e"]

            for _ in range(3):                                   # resize, move, label: undone one by one
                page.keyboard.press("Control+z")
            assert _label(page, "r")["lines"] == []
            page.keyboard.press("Control+Shift+z")
            assert " ".join(_label(page, "r")["lines"]) == LONG
            assert errors == []
        finally:
            chrome.close()


def test_enter_edits_the_selected_shape_and_an_emptied_label_goes(tmp_path):
    index = render(tmp_path / "page", "whiteboard", BOARD, "Board")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page, errors = _open(chrome, index, dark=True)
            ellipse = _box(page, '.board-svg [data-id="e"] ellipse')
            page.mouse.click(ellipse["x"] + ellipse["width"] / 2, ellipse["y"] + ellipse["height"] / 2)
            page.keyboard.press("Enter")
            page.locator("textarea.board-editor.on-shape").wait_for(timeout=3000)
            page.keyboard.type("Customers love it")
            page.mouse.click(1200, 760)                          # away: written
            found = _label(page, "e")
            assert found["lines"] and " ".join(found["lines"]) == "Customers love it"
            _inside_and_centred(found)
            assert found["fill"] != "rgb(42, 37, 32)"            # the default ink reads on the dark canvas
            page.mouse.dblclick(ellipse["x"] + ellipse["width"] / 2, ellipse["y"] + ellipse["height"] / 2)
            page.locator("textarea.board-editor.on-shape").wait_for(timeout=3000)
            page.keyboard.press("Control+a")
            page.keyboard.press("Delete")
            page.keyboard.press("Escape")
            assert _label(page, "e")["lines"] == []
            assert "text" not in {item["id"]: item for item in _saved(page)}["e"]
            assert errors == []
        finally:
            chrome.close()


def test_the_exports_board_txt_and_the_view_carry_the_labels():
    labelled = {"board.json": json.dumps({"items": [
        {"id": "r", "type": "rect", "x": 0, "y": 0, "w": 160, "h": 60, "text": LONG},
        {"id": "e", "type": "ellipse", "x": 300, "y": 0, "w": 200, "h": 120, "text": "Café & <tea>", "color": "#1971c2"}]})}
    board = whiteboard.load(labelled)
    assert board["items"][0]["size"] == 20 and "size" not in whiteboard.load(BOARD)["items"][0]
    svg = kinds.export("whiteboard", "svg", labelled, "B").content.decode()
    assert 'text-anchor="middle"' in svg and "Café &amp;" in svg and "&lt;tea&gt;" in svg and 'fill="#2a2520" text-anchor' in svg
    lines = board_text.label_lines(board["items"][0])
    assert len(lines) >= 3 and all(f">{line}</tspan>" in svg for line in lines)
    png = kinds.export("whiteboard", "png", labelled, "B")
    assert png.ok and png.content[:4] == b"\x89PNG"

    made, problems = board_text.parse("box: Website\ncircle: A very long label that needs several lines here\n"
                                      "arrow: Website -> #2")
    shapes = [item for item in made["items"] if item["type"] in ("rect", "ellipse")]
    assert problems == [] and [item["type"] for item in made["items"]] == ["rect", "ellipse", "arrow"]
    assert shapes[0]["text"] == "Website" and shapes[1]["size"] < 20
    assert all(board_text.label_height(shape) <= shape["h"] + 0.1 for shape in shapes)
    view = board_ops.view(whiteboard.load({"board.json": json.dumps(made)}))
    assert "#1 box: Website" in view and "#2 circle: A very long label" in view and "arrow: #1 -> #2" in view
    renamed = json.loads(board_ops.apply(json.dumps(made), [{"op": "replace", "at": "Website", "text": "Shop"}])
                         ["board.json"])
    assert [item.get("text") for item in renamed["items"] if item["type"] == "rect"] == ["Shop"]

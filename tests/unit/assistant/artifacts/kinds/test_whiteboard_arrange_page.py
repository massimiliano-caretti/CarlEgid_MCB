"""
The whiteboard's Arrange panel and keys (assets/board_arrange.js), as in Excalidraw: align and distribute a
selection (a group moves as one), group / ungroup (Ctrl+G / Ctrl+Shift+G; a click on one item selects its group and a
drag moves it whole; a duplicate is a group of its own), bring forward / send backward; each one undo step, arrows
attached to what moved follow it; kept in board.json and in the SVG export (<g data-group>). The pure parts in node,
the page with a real mouse and keyboard in headless Chrome, on a phone in the dark too.
"""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.kinds.base import ASSETS
from engine.assistant.artifacts.kinds.whiteboard import load
from tests.support.applice_browser import BRIDGE, browser, render, watch_errors

ITEMS = [
    {"id": "a", "type": "rect", "x": 0, "y": 0, "w": 100, "h": 60, "fill": "#228be659"},
    {"id": "b", "type": "rect", "x": 300, "y": 90, "w": 60, "h": 90, "fill": "#40c05759"},
    {"id": "c", "type": "ellipse", "x": 520, "y": 200, "w": 120, "h": 70, "fill": "#fcc41959"},
    {"id": "arrow", "type": "arrow", "points": [[100, 30], [520, 235]], "from": "a", "to": "c"},
]
BOARD = {"board.json": json.dumps({"items": ITEMS})}
PURE = r"""
const vm = require("node:vm"), fs = require("node:fs"), path = require("node:path");
const context = vm.createContext({}); context.window = context;
for (const name of ["board_draw.js", "board_arrange.js"]) vm.runInContext(fs.readFileSync(path.join(process.argv[1], name), "utf8"), context);
const A = context.CarlEgidBoardArrange, copy = () => JSON.parse(process.argv[2]);
const left = copy(); A.align(left, "left");
const middle = copy(); A.align(middle, "middle");
const spread = copy().slice(0, 3); spread[1].group = "g"; A.distribute(spread, "horizontal");
const grouped = copy(); grouped[0].group = grouped[1].group = "g"; A.align(grouped, "top");
const ids = (list) => list.map((i) => i.id);
console.log(JSON.stringify({ left: left.map((i) => i.x ?? i.points[0][0]), middle: middle.map((i) => i.y + (i.h || 0) / 2),
  spread: spread.map((i) => i.x), grouped: grouped.slice(0, 3).map((i) => i.y), units: A.units(grouped.slice(0, 3)).length,
  forward: ids(A.forward(copy(), ["a"], 1)), backward: ids(A.forward(copy(), ["c", "arrow"], -1)),
  front: ids(A.forward(copy(), ["a", "b"], Infinity)), back: ids(A.forward(copy(), ["c"], -Infinity)) }));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_align_distribute_and_order_in_node():
    found = json.loads(subprocess.run(["node", "-e", PURE, str(ASSETS), json.dumps(ITEMS)], capture_output=True,
                                      text=True, timeout=30, check=True).stdout)
    assert found["left"] == [0, 0, 0, 0]
    assert found["middle"][:3] == [135, 135, 135]
    # a: 0..100, b: 300..360, c: 520..640; free room 640 - 280 = 360, two gaps of 180
    assert found["spread"] == [0, 280, 520]
    assert found["grouped"] == [0, 90, 0] and found["units"] == 2          # the group a + b moved as one (already on top)
    assert found["forward"] == ["b", "a", "c", "arrow"]
    assert found["backward"] == ["a", "c", "arrow", "b"]
    assert found["front"] == ["c", "arrow", "a", "b"] and found["back"] == ["c", "a", "b", "arrow"]


def test_groups_are_kept_and_exported():
    board = load({"board.json": json.dumps({"items": [{**ITEMS[0], "group": "g1"}, {**ITEMS[1], "group": "g1"},
                                                     {**ITEMS[2], "group": "lonely"}, {**ITEMS[3], "group": "x<y"}]})})
    assert [item.get("group") for item in board["items"]] == ["g1", "g1", None, None]      # a group of one is none
    svg = kinds.export("whiteboard", "svg", {"board.json": json.dumps(board)}, "B").content.decode("utf-8")
    assert svg.count('<g data-group="g1">') == 1
    inside = svg.split('<g data-group="g1">', 1)[1].split("</g>", 1)[0]
    assert inside.count("<rect") == 2 and "<ellipse" not in inside
    assert "<ellipse" in svg.split("</g>", 1)[1]                      # the items after the group are drawn too
    plain = kinds.export("whiteboard", "svg", {"board.json": json.dumps({"items": ITEMS})}, "B").content.decode("utf-8")
    assert "data-group" not in plain and plain.count("<rect") >= 3 and "<ellipse" in plain   # no group: every item


playwright = pytest.importorskip("playwright.sync_api")


def _open(chrome, index, width=1280, dark=False):
    page = chrome.new_page(viewport={"width": width, "height": 800})
    if dark:
        page.emulate_media(color_scheme="dark")
    errors = watch_errors(page)
    page.add_init_script(BRIDGE)
    page.goto(index.as_uri())
    page.wait_for_selector(".board-svg")
    return page, errors


def _model(page) -> list[dict]:
    count = page.evaluate("() => window.__published.length")
    page.keyboard.press("Control+s")
    page.wait_for_function("n => window.__published.length > n", arg=count, timeout=5000)
    return json.loads(page.evaluate("() => window.__published.at(-1).files['board.json']"))["items"]


def _click(page, item_id, shift=False):
    box = page.locator(f'.board-svg [data-id="{item_id}"]').bounding_box()
    if shift:
        page.keyboard.down("Shift")
    page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] - 12)    # below the arrow
    if shift:
        page.keyboard.up("Shift")


def test_arrange_group_and_order_in_the_page(tmp_path):
    index = render(tmp_path / "page", "whiteboard", BOARD, "Board")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        page, errors = _open(chrome, index)
        opener = page.locator('[data-act="arrange"]')
        assert opener.is_disabled()                                               # nothing chosen
        _click(page, "a"); _click(page, "b", shift=True); _click(page, "c", shift=True)
        opener.click()
        panel = page.locator(".board-arrange")
        assert panel.is_visible() and not panel.locator('[data-arrange="horizontal"]').is_disabled()
        assert panel.locator('[data-arrange="ungroup"]').is_disabled()
        panel.locator('[data-arrange="top"]').click()
        items = {item["id"]: item for item in _model(page)}
        assert [items[k]["y"] for k in "abc"] == [0, 0, 0]
        arrow = items["arrow"]["points"]                                         # it followed its shapes
        assert arrow[1][1] < 70 and arrow[0][1] < 60
        panel.locator('[data-arrange="horizontal"]').click()
        assert [item["x"] for item in _model(page) if item["id"] in "abc"] == [0, 280, 520]
        page.keyboard.press("Escape")
        page.keyboard.press("Control+z")                                          # one undo step each
        assert [item["x"] for item in _model(page) if item["id"] in "abc"] == [0, 300, 520]
        page.keyboard.press("Control+z")
        assert [item["y"] for item in _model(page) if item["id"] in "abc"] == [0, 90, 200]

        page.keyboard.press("Control+g")                                          # a, b and c: one group
        groups = {item["id"]: item.get("group") for item in _model(page)}
        assert groups["a"] and groups["a"] == groups["b"] == groups["c"] and not groups["arrow"]
        page.mouse.click(1200, 760)                                               # nothing chosen, then one click
        _click(page, "b")                                                         # selects the whole group
        start = page.locator('.board-svg [data-id="b"]').bounding_box()
        page.mouse.move(start["x"] + 6, start["y"] + 40)
        page.mouse.down()
        page.mouse.move(start["x"] + 46, start["y"] + 80, steps=5)
        page.mouse.up()
        moved = {item["id"]: item for item in _model(page)}
        zoom = page.evaluate("() => parseFloat(document.querySelector('.zoom-level').textContent) / 100")
        assert abs(moved["a"]["x"] - 40 / zoom) < 2 and abs(moved["c"]["y"] - (200 + 40 / zoom)) < 2   # all of it
        page.keyboard.press("Control+d")                                          # a duplicate: a group of its own
        copies = _model(page)
        assert len({item.get("group") for item in copies if item.get("group")}) == 2
        page.keyboard.press("Control+z")
        _click(page, "a")
        page.keyboard.press("Control+Shift+g")
        assert not any(item.get("group") for item in _model(page))

        page.mouse.click(1200, 760)
        _click(page, "a")
        page.keyboard.press("Control+]")                                          # one step up
        assert [item["id"] for item in _model(page)] == ["b", "a", "c", "arrow"]
        page.keyboard.press("Control+Shift+]")                                    # to the front
        assert [item["id"] for item in _model(page)][-1] == "a"
        page.keyboard.press("Control+[")
        assert [item["id"] for item in _model(page)] == ["b", "c", "a", "arrow"]
        page.keyboard.press("Control+Shift+ArrowRight")                           # one item: nothing to align with
        assert [item["id"] for item in _model(page)] == ["b", "c", "a", "arrow"]
        page.keyboard.press("?")
        assert "Ctrl+G" in page.locator(".board-help").inner_text()
        assert errors == []
        chrome.close()


def test_arrange_panel_on_a_phone_in_the_dark(tmp_path):
    index = render(tmp_path / "page", "whiteboard", BOARD, "Board")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        page, errors = _open(chrome, index, width=390, dark=True)
        page.keyboard.press("Control+a")
        opener = page.locator('[data-act="arrange"]')
        opener.scroll_into_view_if_needed()
        opener.click()
        panel = page.locator(".board-arrange")
        box = panel.bounding_box()
        assert box["x"] >= 0 and box["x"] + box["width"] <= 390
        first = panel.locator("button").first
        assert first.evaluate("n => document.activeElement === n")                # the keyboard is in the panel
        colours = first.evaluate("n => [getComputedStyle(n).color, getComputedStyle(n).backgroundColor]")
        assert colours[0] != colours[1] and colours[1] != "rgb(255, 255, 255)"
        page.keyboard.press("Escape")
        assert not panel.is_visible() and opener.evaluate("n => document.activeElement === n")
        assert errors == []
        chrome.close()

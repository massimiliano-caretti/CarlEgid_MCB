"""The spreadsheet's freeze panes driven with real keys and drags (sheet_freeze.js): the toolbar's Freeze menu by
keyboard alone (rows, up to the selected column, its ticks, Escape back to the button), the frozen rows held in
place while the sheet scrolls, the two bars at the corner dragged to freeze and back to unfreeze, the menu on a phone;
saved into sheet.json and exported as the .xlsx's frozen panes with the frozen rows repeated on each printed page."""

from __future__ import annotations

import io
import json

import pytest

from engine.assistant.artifacts.kinds import spreadsheet
from tests.unit.assistant.artifacts.kinds.page_driver import opened, published

READY = "window.CarlEgidSheet && document.querySelector('.grid-wrap .c')"
LONG = {"sheets": [{"name": "Log", "cells": {
    "A1": {"v": "Day"}, "B1": {"v": "Steps"}, "C1": {"v": "Sleep"}, "D1": {"v": "Mood"},
    **{f"A{r}": {"v": f"Day {r - 1}"} for r in range(2, 120)}, **{f"B{r}": {"v": 4000 + r * 37} for r in range(2, 120)},
    **{f"C{r}": {"v": 6 + r % 3} for r in range(2, 120)}, **{f"D{r}": {"v": "ok"} for r in range(2, 120)}}}], "active": 0}


def _goto(page, ref):
    page.locator(".name-box").click()
    page.locator(".name-box").fill(ref)
    page.keyboard.press("Enter")


def _frozen(page):
    return page.evaluate("[CarlEgidSheet.sheet().freeze || 0, CarlEgidSheet.sheet().freezeCols || 0]")


def test_freeze_menu_by_keyboard_scroll_and_save(tmp_path):
    with opened(tmp_path, "spreadsheet", {"sheet.json": json.dumps(LONG)}, "Log") as (page, errors):
        page.wait_for_function(READY, timeout=20000)
        _goto(page, "C5")
        button = page.locator('[data-act="freeze"]')
        button.focus()
        page.keyboard.press("Enter")
        menu = page.get_by_role("menu", name="Freeze")
        assert button.get_attribute("aria-expanded") == "true"
        items = menu.get_by_role("menuitemradio")
        assert items.all_inner_texts() == ["No rows", "1 row", "2 rows", "Up to row 5", "No columns", "1 column",
                                           "2 columns", "Up to column C"]
        assert menu.get_by_role("menuitemradio", name="No rows").get_attribute("aria-checked") == "true"
        assert page.evaluate("document.activeElement.textContent") == "No rows"   # the checked item has the focus
        page.keyboard.press("ArrowDown")
        page.keyboard.press("Enter")
        assert _frozen(page) == [1, 0] and not menu.is_visible()
        button.focus()
        page.keyboard.press("ArrowDown")                              # ArrowDown on the button opens it too
        assert page.evaluate("document.activeElement.textContent") == "1 row"
        page.keyboard.press("End")
        page.keyboard.press("Enter")
        assert _frozen(page) == [1, 3]
        button.focus()
        page.keyboard.press("Enter")
        assert menu.get_by_role("menuitemradio", name="Up to column C").get_attribute("aria-checked") == "true"
        page.keyboard.press("Escape")
        assert not menu.is_visible() and page.evaluate("document.activeElement.dataset.act") == "freeze"
        header = page.locator(".band.top .c", has_text="Steps")
        before = header.bounding_box()["y"]
        page.locator(".grid-wrap").evaluate("w => { w.scrollTop = 1200; w.scrollLeft = 300; }")
        page.wait_for_timeout(100)
        assert header.bounding_box()["y"] == before                    # the frozen row stays while the rest scrolls
        assert page.locator(".rg.frz-c .c", has_text="Day 60").count() == 1   # frozen columns drawn beside the scroll
        page.locator(".grid-wrap").focus()
        page.keyboard.press("Control+z")
        assert _frozen(page) == [1, 0]
        page.keyboard.press("Control+y")
        page.keyboard.press("Control+s")
        page.wait_for_function("window.__log.publish.length > 0")
        saved = json.loads(published(page, "sheet.json"))
        assert errors == []
    sheet = saved["sheets"][0]
    assert (sheet["freeze"], sheet["freezeCols"]) == (1, 3)
    openpyxl = pytest.importorskip("openpyxl")
    result = spreadsheet.EXPORTS["xlsx"].run({"sheet.json": json.dumps(saved).encode()}, "Log")
    target = openpyxl.load_workbook(io.BytesIO(result.content))["Log"]
    assert target.freeze_panes == "D2" and target.print_title_rows == "$1:$1" and target.print_title_cols == "$A:$C"


def test_drag_the_corner_bars_to_freeze_and_back(tmp_path):
    with opened(tmp_path, "spreadsheet", {"sheet.json": json.dumps(LONG)}, "Log") as (page, errors):
        page.wait_for_function(READY, timeout=20000)
        wrap = page.locator(".grid-wrap").bounding_box()
        bar = page.locator(".frz-bar.rows").bounding_box()
        page.mouse.move(bar["x"] + bar["width"] / 2, bar["y"] + 3)
        page.mouse.down()
        page.mouse.move(bar["x"] + 20, wrap["y"] + 26 + 26 * 2 + 4, steps=5)   # just past row 2's middle line
        assert page.locator(".frz-guide.rows").is_visible()
        page.mouse.up()
        assert _frozen(page) == [2, 0]
        bar = page.locator(".frz-bar.cols").bounding_box()
        page.mouse.move(bar["x"] + 3, bar["y"] + 8)
        page.mouse.down()
        page.mouse.move(wrap["x"] + 46 + 104 * 1 + 70, bar["y"] + 8, steps=5)   # past the middle of column B
        page.mouse.up()
        assert _frozen(page) == [2, 2]
        assert page.locator(".frz-bar.rows").get_attribute("class").split() == ["frz-bar", "rows", "on"]
        bar = page.locator(".frz-bar.rows").bounding_box()            # sits on the frozen edge; back to the corner
        page.mouse.move(bar["x"] + 20, bar["y"] + 3)
        page.mouse.down()
        page.mouse.move(bar["x"] + 20, wrap["y"] + 30, steps=5)
        page.mouse.up()
        assert _frozen(page) == [0, 2]
        assert errors == []


def test_the_freeze_menu_on_a_phone(tmp_path):
    with opened(tmp_path, "spreadsheet", {"sheet.json": json.dumps(LONG)}, "Log", width=390, height=820) as (page, errors):
        page.wait_for_function(READY, timeout=20000)
        page.locator('[data-act="more"]').click()
        page.locator('[data-act="freeze"]').click()
        menu = page.get_by_role("menu", name="Freeze")
        box = menu.bounding_box()
        assert box["x"] >= 0 and box["x"] + box["width"] <= 390 and box["y"] < 300   # under the toolbar, in sight
        menu.get_by_role("menuitemradio", name="2 rows").click()
        assert _frozen(page) == [2, 0]
        assert errors == []

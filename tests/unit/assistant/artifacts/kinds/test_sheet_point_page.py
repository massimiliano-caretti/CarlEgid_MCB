"""
Writing a formula in the spreadsheet page by pointing, as in Google Sheets and Excel (assets/sheet.js), with a real
mouse in headless Chrome: after "=", an operator or "(" a click on a cell puts its reference in the formula, a drag
its range, a second click replaces the reference just put; a click while no formula waits for one still selects (it
used to end the edit at once, so a formula could only be typed).
"""

from __future__ import annotations

import json

import pytest

from engine.assistant.artifacts.examples import source
from tests.support.applice_browser import browser, render, watch_errors
from tests.unit.assistant.artifacts.kinds.page_driver import BRIDGE, published

playwright = pytest.importorskip("playwright.sync_api")


def _centre(page, col: int, row: int) -> tuple[float, float]:
    head, side = page.locator(f'.ch[data-c="{col}"]').bounding_box(), page.locator(f'.rh-c[data-r="{row}"]').bounding_box()
    return head["x"] + head["width"] / 2, side["y"] + side["height"] / 2


def test_a_formula_is_written_by_clicking_and_dragging_over_cells(tmp_path):
    index = render(tmp_path / "page", "spreadsheet", source("party_budget"), "Party")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page = chrome.new_page(viewport={"width": 1280, "height": 860}, locale="en-US")
            errors = watch_errors(page)
            page.add_init_script(BRIDGE)
            page.goto(index.as_uri())
            page.locator(".name-box").fill("F2")
            page.keyboard.press("Enter")
            page.keyboard.type("=SUM(")
            page.mouse.move(*_centre(page, 1, 1))                         # B2 ... B5
            page.mouse.down()
            page.mouse.move(*_centre(page, 1, 4), steps=5)
            page.mouse.up()
            page.keyboard.type(")*")
            page.mouse.click(*_centre(page, 2, 1))                        # C2, then C3 in its place
            page.mouse.click(*_centre(page, 2, 2))
            assert page.locator(".cell-editor").input_value() == "=SUM(B2:B5)*C3"
            assert page.locator(".formula-input").input_value() == "=SUM(B2:B5)*C3"
            page.keyboard.press("Enter")
            page.mouse.click(*_centre(page, 0, 3))                        # no formula being written: a selection
            assert page.locator(".name-box").input_value() == "A4"
            page.keyboard.press("Control+s")
            page.wait_for_timeout(600)
            cell = json.loads(published(page, "sheet.json"))["sheets"][0]["cells"]["F2"]
            assert cell["f"] == "=SUM(B2:B5)*C3" and cell["v"] == pytest.approx(20 * 1.8)
            assert errors == []
        finally:
            chrome.close()

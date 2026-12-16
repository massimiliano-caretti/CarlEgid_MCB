"""
The design page driven with a real mouse and keyboard in headless Chrome (assets/design.js): a double-click edits a
text (the first press used to redraw the canvas, so the browser never saw a double-click), every edit can be undone
and redone (Ctrl+Z, Ctrl+Shift+Z, Ctrl+Y, the toolbar's buttons), and the exports draw in the page's font.
"""

from __future__ import annotations

import json

import pytest

from engine.assistant.artifacts.kinds import design
from tests.support.applice_browser import BRIDGE, browser, render, watch_errors

playwright = pytest.importorskip("playwright.sync_api")

SOURCE = {"design.json": json.dumps({"width": 800, "height": 500, "shapes": [
    {"id": "box", "type": "rect", "x": 40, "y": 40, "w": 200, "h": 120, "fill": "#2a78d6"},
    {"id": "title", "type": "text", "x": 300, "y": 60, "text": "Plant diary", "size": 40}]})}


def _texts(page) -> list[str]:
    return page.evaluate("() => [...document.querySelectorAll('.stage svg text[data-id]')].map(n => n.textContent)")


def _box_x(page) -> float:
    return float(page.locator('.stage svg rect[data-id="box"]').get_attribute("x"))


def test_the_exports_carry_the_page_font():
    drawn = design.design_svg(design.load(SOURCE), standalone=True)
    assert f'font-family="{design.FONT_STACK}"' in drawn and "sans-serif" in design.FONT_STACK
    assert '"' not in design.FONT_STACK                                  # safe inside the attribute
    svg = design.EXPORTS["svg"].run(SOURCE, "Plant").content.decode()
    assert f'font-family="{design.FONT_STACK}"' in svg


def test_double_click_edits_a_text_and_every_edit_undoes(tmp_path):
    index = render(tmp_path / "page", "design", SOURCE, "Plant")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page = chrome.new_page(viewport={"width": 1280, "height": 900})
            errors = watch_errors(page)
            page.add_init_script(BRIDGE)
            page.goto(index.as_uri())
            page.wait_for_selector('.stage svg text[data-id="title"]')
            assert page.locator('[data-tool="undo"]').is_disabled()

            page.locator('.stage svg text[data-id="title"]').dblclick()        # not selected before: two presses
            field = page.locator(".stage textarea.text-editor")
            field.wait_for(timeout=3000)
            assert page.evaluate("() => document.activeElement.classList.contains('text-editor')")
            page.keyboard.type("Garden log")                                    # the text is selected: replaced
            page.keyboard.press("Control+Enter")
            assert field.count() == 0 and "Garden log" in _texts(page)

            page.locator('.stage svg text[data-id="title"]').dblclick()        # selected already: edits again
            page.locator(".stage textarea.text-editor").wait_for(timeout=3000)
            page.keyboard.press("End")
            page.keyboard.type(" 2")
            page.mouse.click(1200, 880)                                         # away: the edit is kept
            assert "Garden log 2" in _texts(page)

            box = page.locator('.stage svg rect[data-id="box"]').bounding_box()
            start = _box_x(page)
            page.mouse.move(box["x"] + 20, box["y"] + 20)
            page.mouse.down()
            page.mouse.move(box["x"] + 120, box["y"] + 60, steps=6)
            page.mouse.up()
            moved = _box_x(page)
            assert moved > start + 50
            page.keyboard.press("ArrowRight")                                   # nudges of one shape: one step
            page.keyboard.press("ArrowRight")
            page.keyboard.press("Delete")
            assert page.locator('.stage svg rect[data-id="box"]').count() == 0
            page.locator('.toolbar [data-tool="ellipse"]').click()
            assert page.locator(".stage svg ellipse[data-id]").count() == 1

            page.keyboard.press("Control+z")                                    # the added ellipse
            assert page.locator(".stage svg ellipse[data-id]").count() == 0
            page.keyboard.press("Control+z")                                    # the delete
            assert _box_x(page) == moved + 2
            page.keyboard.press("Control+z")                                    # both nudges
            assert _box_x(page) == moved
            page.locator('.toolbar [data-tool="undo"]').click()                 # the move
            assert _box_x(page) == start
            page.keyboard.press("Control+z")
            assert "Garden log" in _texts(page) and "Garden log 2" not in _texts(page)
            page.keyboard.press("Control+z")
            assert "Plant diary" in _texts(page)
            assert page.locator('[data-tool="undo"]').is_disabled()
            page.keyboard.press("Control+Shift+z")
            assert "Garden log" in _texts(page)
            page.keyboard.press("Control+y")
            page.locator('.toolbar [data-tool="redo"]').click()
            assert "Garden log 2" in _texts(page) and _box_x(page) == moved

            page.keyboard.press("Control+s")
            page.wait_for_function("() => window.__published.length === 1", timeout=5000)
            saved = json.loads(page.evaluate("() => window.__published[0].files['design.json']"))
            title = next(shape for shape in saved["shapes"] if shape["id"] == "title")
            assert title["text"] == "Garden log 2"
            assert errors == []
        finally:
            chrome.close()

"""
The whiteboard page driven with a real mouse and keyboard in headless Chrome (assets/board.js): a click with the Text
or the Sticky-note tool opens an editor that keeps the focus (it used to open on pointerdown and lose it to the board
at once, so the letters typed then switched tools), and a text or note left empty never enters the undo history.
"""

from __future__ import annotations

import json

import pytest

from tests.support.applice_browser import BRIDGE, browser, render, watch_errors

playwright = pytest.importorskip("playwright.sync_api")
EMPTY = {"board.json": json.dumps({"items": []})}


def _items(page) -> list[str]:
    return page.evaluate("() => [...document.querySelectorAll('.board-svg [data-id]')].map(n => n.textContent)")


def _pressed(page) -> str:
    return page.locator('.board-bar [aria-pressed="true"]').get_attribute("data-act")


def _open(chrome, index):
    page = chrome.new_page(viewport={"width": 1280, "height": 800})
    errors = watch_errors(page)
    page.add_init_script(BRIDGE)
    page.goto(index.as_uri())
    page.wait_for_selector(".board-svg")
    return page, errors


def test_text_and_note_tools_write_with_a_click(tmp_path):
    index = render(tmp_path / "page", "whiteboard", EMPTY, "Board")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page, errors = _open(chrome, index)
            page.locator('[data-act="tool-text"]').click()
            page.mouse.click(400, 300)
            editor = page.locator("textarea.board-editor")
            editor.wait_for(timeout=3000)
            assert page.evaluate("() => document.activeElement.classList.contains('board-editor')")
            page.keyboard.type("Plant tomatoes")                     # p, t, e, o, a, n... are tool shortcuts
            assert editor.count() == 1 and _pressed(page) == "tool-select"
            page.keyboard.press("Escape")
            assert editor.count() == 0 and _items(page) == ["Plant tomatoes"]

            page.locator('[data-act="tool-note"]').click()
            page.mouse.click(700, 300)
            page.locator("textarea.board-editor").wait_for(timeout=3000)
            page.keyboard.type("Water at dawn")
            page.mouse.click(1000, 650)                               # away: the note is kept
            assert _items(page) == ["Plant tomatoes", "Water at dawn"]
            assert _pressed(page) == "tool-select"
            page.keyboard.press("r")                                  # no editor open: shortcuts work again
            assert _pressed(page) == "tool-rect"
            assert errors == []
        finally:
            chrome.close()


def test_an_abandoned_text_or_note_leaves_no_history(tmp_path):
    index = render(tmp_path / "page", "whiteboard", EMPTY, "Board")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page, errors = _open(chrome, index)
            for tool in ("tool-text", "tool-note"):
                page.locator(f'[data-act="{tool}"]').click()
                page.mouse.click(400, 300)
                page.locator("textarea.board-editor").wait_for(timeout=3000)
                page.keyboard.press("Escape")                          # nothing written
                assert _items(page) == []
            assert page.locator('[data-act="undo"]').is_disabled()
            assert "on" not in (page.locator(".office-dot").get_attribute("class") or "").split()

            page.locator('[data-act="tool-text"]').click()
            page.mouse.click(300, 250)
            page.locator("textarea.board-editor").wait_for(timeout=3000)
            page.keyboard.type("Kept")
            page.keyboard.press("Escape")
            page.mouse.dblclick(600, 500)                              # a double-click on the board: a text, empty
            page.locator("textarea.board-editor").wait_for(timeout=3000)
            page.keyboard.press("Escape")
            assert _items(page) == ["Kept"]
            page.keyboard.press("Control+z")                           # the written text, not an invisible one
            assert _items(page) == [] and page.locator('[data-act="undo"]').is_disabled()
            page.keyboard.press("Control+y")
            assert _items(page) == ["Kept"]
            assert errors == []
        finally:
            chrome.close()

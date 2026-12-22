"""
The document editor's keys and lists, typed in headless Chrome (assets/doc_editor.js), as a Google Docs user types:

  - a list made from a line (the Bulleted / Numbered list button, or Ctrl+Shift+8 / 7) keeps the caret at the end of
    the text: Chrome put it at the start of the line, so the next Enter made an empty item above the text;
  - Ctrl+Alt+0..6 normal text and headings, Ctrl+Shift+7 / 8 / 9 numbered, bulleted and checklist, Alt+Shift+5
    strikethrough; the toolbar's tooltips name them;
  - the Checklist button turns the line the caret is in into a checklist item (it added a "To do" item beside it);
  - "[ ] " and "[x] " typed at the start of a line make a checklist item, as "- " makes a bulleted one;
  - a checklist item is drawn with its box where the bullet would be, and no bullet beside it.
"""

from __future__ import annotations

import pytest

from tests.support.applice_browser import browser, render, watch_errors
from tests.unit.assistant.artifacts.kinds.page_driver import BRIDGE, published

playwright = pytest.importorskip("playwright.sync_api")
SOURCE = {"index.md": "# Plan\n\nFirst paragraph.\n"}


def _typed(chrome, index, steps) -> str:
    """The Markdown saved after `steps` typed on a new line under the first paragraph (what follows it)."""
    page = chrome.new_page(viewport={"width": 1280, "height": 860}, locale="en-US")
    errors = watch_errors(page)
    page.add_init_script(BRIDGE)
    page.goto(index.as_uri())
    page.get_by_role("button", name="Edit").click()
    page.wait_for_timeout(400)
    page.locator("main.document p").first.click()
    page.keyboard.press("End")
    page.keyboard.press("Enter")
    steps(page)
    page.keyboard.press("Control+s")
    page.wait_for_timeout(800)
    saved = published(page, "index.md")
    page.close()
    assert errors == []
    return saved.split("First paragraph.\n", 1)[1].strip()


def _then_after(page):
    page.keyboard.press("Enter")
    page.keyboard.press("Enter")
    page.keyboard.type("after")


def test_a_list_made_from_a_line_keeps_the_caret_at_its_end(tmp_path):
    index = render(tmp_path / "page", "document", SOURCE, "Plan")

    def by_button(command):
        def steps(page):
            page.keyboard.type("one")
            page.locator(f'[data-cmd="{command}"]').click()
            _then_after(page)
        return steps

    def by_key(key):
        def steps(page):
            page.keyboard.type("one")
            page.keyboard.press(key)
            _then_after(page)
        return steps
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            assert _typed(chrome, index, by_button("insertOrderedList")) == "1. one\n\nafter"
            assert _typed(chrome, index, by_button("insertUnorderedList")) == "- one\n\nafter"
            assert _typed(chrome, index, by_key("Control+Shift+7")) == "1. one\n\nafter"
            assert _typed(chrome, index, by_key("Control+Shift+8")) == "- one\n\nafter"
        finally:
            chrome.close()


def test_google_docs_keys_and_checklists(tmp_path):
    index = render(tmp_path / "page", "document", SOURCE, "Plan")

    def headings(page):
        page.keyboard.type("Big")
        page.keyboard.press("Control+Alt+2")
        page.keyboard.type(" title")
        page.keyboard.press("Enter")
        page.keyboard.type("Back to text")
        page.keyboard.press("Control+Alt+3")
        page.keyboard.press("Control+Alt+0")
        page.keyboard.press("Enter")
        page.keyboard.type("gone")
        page.keyboard.press("Shift+Home")
        page.keyboard.press("Alt+Shift+5")

    def checklist_key(page):
        page.keyboard.type("buy milk")
        page.keyboard.press("Home")
        page.keyboard.press("Control+Shift+9")
        page.keyboard.type("now ")
        page.keyboard.press("End")
        page.keyboard.press("Enter")
        page.keyboard.type("eggs")
        _then_after(page)

    def checklist_button(page):
        page.keyboard.type("water the plants")
        page.locator('[data-act="checklist"]').click()
        _then_after(page)

    def typed_boxes(page):
        page.keyboard.type("[ ] open")
        page.keyboard.press("Enter")
        page.keyboard.press("Enter")
        page.keyboard.type("[x] closed")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            assert _typed(chrome, index, headings) == "## Big title\n\nBack to text\n\n~~gone~~"
            assert _typed(chrome, index, checklist_key) == "- [ ] now buy milk\n- [ ] eggs\n\nafter"
            assert _typed(chrome, index, checklist_button) == "- [ ] water the plants\n\nafter"
            assert _typed(chrome, index, typed_boxes) == "- [ ] open\n\n- [x] closed"
            page = chrome.new_page(locale="en-US")
            page.add_init_script(BRIDGE)
            page.goto(index.as_uri())
            titles = page.evaluate("""() => ['[data-act=block]', '[data-cmd=bold]', '[data-cmd=insertOrderedList]',
                                              '[data-act=checklist]', '[data-act=link]']
                                     .map(s => document.querySelector(s).title)""")
            assert titles == ["Text style (Ctrl+Alt+0…6)", "Bold (Ctrl+B)", "Numbered list (Ctrl+Shift+7)",
                              "Checklist (Ctrl+Shift+9)", "Link (Ctrl+K)"], titles
        finally:
            chrome.close()


def test_a_checklist_on_an_empty_line_is_an_empty_item_with_the_caret_in_it(tmp_path):
    """As in Google Docs: the Checklist button (or Ctrl+Shift+9) on an empty line gives an empty item, the caret after
    its box, ready to type (it wrote the placeholder "To do", which the user had to select and delete)."""
    index = render(tmp_path / "page", "document", SOURCE, "Plan")

    def by_button(page):
        page.locator('[data-act="checklist"]').click()
        assert "To do" not in page.inner_text("main.document")
        page.keyboard.type("call the bank")
        _then_after(page)

    def by_key(page):
        page.keyboard.press("Control+Shift+9")
        page.keyboard.type("pay rent")
        page.keyboard.press("Enter")
        page.keyboard.type("book flights")
        _then_after(page)
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            assert _typed(chrome, index, by_button) == "- [ ] call the bank\n\nafter"
            assert _typed(chrome, index, by_key) == "- [ ] pay rent\n- [ ] book flights\n\nafter"
        finally:
            chrome.close()


def test_a_checklist_item_has_its_box_and_no_bullet(tmp_path):
    index = render(tmp_path / "page", "document",
                   {"index.md": "# Trip\n\n- [ ] tickets\n- [x] passport\n\n- plain item\n\n1. first\n\n"
                                "- [ ] loose one\n\n- [ ] loose two\n"}, "Trip")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page = chrome.new_page(viewport={"width": 1280, "height": 860}, locale="en-US")
            page.goto(index.as_uri())
            styles = page.evaluate("""() => [...document.querySelectorAll('main.document li')].map(li => {
              const box = li.querySelector('input[type=checkbox]'), item = li.getBoundingClientRect();
              return [li.textContent.trim(), getComputedStyle(li).listStyleType,
                      box ? box.getBoundingClientRect().left : null, item.left]; })""")
            kinds = {text: style for text, style, _, _ in styles}
            assert kinds == {"tickets": "none", "passport": "none", "plain item": "disc", "first": "decimal",
                             "loose one": "none", "loose two": "none"}, kinds
            plain_text_left = next(left for text, _, _, left in styles if text == "plain item")
            for text, _, box_left, _ in styles:
                if box_left is not None:                     # the box sits where a bullet is, left of a plain text
                    assert box_left < plain_text_left, (text, box_left, plain_text_left)
        finally:
            chrome.close()

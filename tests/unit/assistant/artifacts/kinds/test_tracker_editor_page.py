"""
The tracker kind's in-page editor (assets/tracker_edit.js on assets/edit_core.js), driven in headless Chrome with
real mouse and keyboard events: items are ticked, given a status, written (Enter adds the next one, Backspace in an
empty one deletes it), moved and deleted, sections are renamed, moved and added, and Save publishes the list in the
form it came in (tracker.md, read back the same by tracker_text.parse; tracker.json with its legend); a blank list
opens ready to type.
"""

from __future__ import annotations

import json

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.examples import source
from engine.assistant.artifacts.kinds import tracker
from engine.assistant.artifacts.kinds.tracker_text import parse, to_markdown
from tests.support.applice_browser import BRIDGE, browser, render, watch_errors

playwright = pytest.importorskip("playwright.sync_api")


def _publish(page) -> dict:
    page.keyboard.press("Control+s")
    page.wait_for_function("() => window.__published.length > 0")
    return page.evaluate("() => window.__published[window.__published.length - 1]")


def test_editing_the_example_list_publishes_markdown_that_reads_back_the_same(tmp_path):
    files = dict(source("kitchen_renovation"))
    before = parse(files["tracker.md"])
    index = render(tmp_path / "page", "tracker", files, "Kitchen")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page = chrome.new_page(locale="en-US", viewport={"width": 1280, "height": 900})
            errors = watch_errors(page)
            page.add_init_script(BRIDGE)
            page.goto(index.as_uri())
            page.get_by_role("button", name="✎ Edit").click()
            page.locator('[data-k="k2"]').check()                     # PLAN-3 done
            page.locator('[data-k="s3"]').select_option("hold")       # PLAN-4 on hold
            page.locator('[data-k="t3"]').click()
            page.keyboard.press("End")
            page.keyboard.press("Enter")                              # a new item after PLAN-4, same section
            page.keyboard.type("Book the skip for the rubble")
            page.keyboard.press("Enter")
            page.keyboard.press("Backspace")                          # the empty one goes again
            assert page.evaluate("() => document.activeElement.value") == "Book the skip for the rubble"
            page.keyboard.press("Alt+ArrowUp")                        # moved above PLAN-4
            page.locator('[data-k="g1-part"]').fill("2. The works (May)")
            page.locator('[data-k="g2-part"]').focus()
            page.keyboard.press("Alt+ArrowUp")                        # the third section above the second
            page.locator(".tre-item").nth(0).get_by_role("button", name="Delete").click()
            page.get_by_role("button", name="+ Add a section").click()
            page.keyboard.press("Tab")
            page.keyboard.press("Tab")
            page.keyboard.press("Tab")                                # past the section's buttons and the tick
            page.keyboard.press("Tab")
            page.keyboard.press("Tab")
            page.keyboard.type("Throw a small party")
            change = _publish(page)
            assert errors == []
        finally:
            chrome.close()
    text = change["files"]["tracker.md"]
    after = parse(text)
    assert set(change["files"]) == {"tracker.md"}
    texts = [item["text"] for item in after["items"]]
    assert "Measure the room and draw the new layout" not in texts                     # deleted
    plan = [item for item in after["items"] if item["part"] == "1. Before the works"]
    assert [item["id"] for item in plan] == ["PLAN-2", "PLAN-3", "", "PLAN-4"]
    assert plan[1]["status"] == "done" and plan[3]["status"] == "hold"
    assert plan[2]["text"] == "Book the skip for the rubble" and plan[2]["number"] == 13
    parts = list(dict.fromkeys(item["part"] for item in after["items"]))
    assert parts == ["1. Before the works", "3. Finishing", "2. The works (May)", "New section"]
    assert after["items"][-1]["text"] == "Throw a small party"
    assert after["notes"] == before["notes"]
    assert parse(to_markdown(after)) == after                                          # parse -> serialize -> parse
    page_html = kinds.render("tracker", {"tracker.md": text}, "Kitchen")["index.html"].decode()
    assert "Throw a small party" in page_html
    csv = kinds.export("tracker", "csv", {"tracker.md": text}, "Kitchen").content.decode()
    assert "Book the skip for the rubble" in csv


def test_a_blank_list_opens_ready_to_type_and_keeps_json_with_its_legend(tmp_path):
    files = kinds.blank("tracker", "Errands")
    index = render(tmp_path / "page", "tracker", files, "Errands")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page = chrome.new_page(locale="en-US", viewport={"width": 390, "height": 800}, has_touch=True)
            errors = watch_errors(page)
            page.add_init_script(BRIDGE)
            page.goto(index.as_uri())
            first = page.get_by_role("button", name="+ Add an item")
            first.wait_for()
            first.tap()
            page.keyboard.type("Milk")
            page.keyboard.press("Enter")
            page.keyboard.type("[later] bread")                     # would read as a status in Markdown
            page.locator('[data-k="k0"]').tap()
            change = _publish(page)
            assert errors == []
        finally:
            chrome.close()
    data = tracker.load({"tracker.json": change["files"]["tracker.json"]})
    assert [(item["status"], item["text"]) for item in data["items"]] == [("done", "Milk"), ("open", "[later] bread")]
    assert json.loads(change["files"]["tracker.json"])["title"] == "Errands"


def test_a_markdown_list_whose_text_would_be_misread_is_saved_as_json(tmp_path):
    index = render(tmp_path / "page", "tracker", {"tracker.md": "# L\n\n1. ⬜ One\n"}, "L")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page = chrome.new_page(locale="en-US")
            page.add_init_script(BRIDGE)
            page.goto(index.as_uri())
            page.get_by_role("button", name="✎ Edit").click()
            page.locator('[data-k="s0"]').select_option("")
            page.locator('[data-k="t0"]').fill("[x] not a box")
            change = _publish(page)
        finally:
            chrome.close()
    assert change["files"]["tracker.md"] is None
    data = tracker.load({"tracker.json": change["files"]["tracker.json"]})
    assert data["items"][0]["text"] == "[x] not a box" and data["items"][0]["status"] == ""

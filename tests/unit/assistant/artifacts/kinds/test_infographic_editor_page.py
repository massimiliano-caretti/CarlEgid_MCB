"""
The infographic kind's in-page editor (assets/infographic_edit.js and infographic_view.js on assets/edit_core.js),
driven in headless Chrome with real mouse and keyboard events over a fake bridge: the page's own drawing gives the
same infographic as the engine's (every text, number, percentage, tick and title of every block kind), a blank
infographic opens ready to type, blocks are added, written, reordered, duplicated and deleted with the view redrawn
live, the colour changes, undo / redo work, Save publishes infographic.json, and the published source is read back
identically by the engine (normalize) and renders what the preview showed. A reader gets no editor.
"""

from __future__ import annotations

import json

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.examples import source
from engine.assistant.artifacts.kinds import infographic
from engine.assistant.artifacts.kinds.infographic_text import normalize, parse
from tests.support.applice_browser import BRIDGE, browser, render, watch_errors

playwright = pytest.importorskip("playwright.sync_api")

EVERY_KIND = """# Every kind of block
Values made up for a test
accent: violet

stat: 72% | of people | a note
stat: 1,234.5 | cups

## Shares of ten parts
share: A | 1
share: B | 2
share: C | 3
share: D | 4
share: E | 5
share: F | 6
share: G | 7
share: H | 8
share: I | 9.5
share: J | 0.3

## A pie
pie: Tiny | 0.4
pie: Big | 99.6

## A donut with a long name
unit: kg
donut: A rather long label here | 12.5
donut: Short | 2.5

## Ups and downs
unit: °C
point: Jan | -3.5
point: Feb | 0
point: Mar | 4
point: Apr | 12.25
point: May | 18
point: Jun | 22
point: Jul | 25
point: Aug | 24
point: Sep | 19
point: Oct | 13
point: Nov | 6
point: Dec | 1
point: Jan2 | -1
point: Feb2 | 2

## Bars
unit: %
bar: One | 42
bar: Two | 1234567.891

## People
icons: 7.5 | 10 | of ten people | person
icons: 3 | 12 | stars | star

step: Plan | first
step: Do | second

fact: One fact
quote: Words said | someone
## Plain words
Some plain text here.

source: Made up.
"""
READER = BRIDGE.replace('role: "owner"', 'role: "viewer"')


def _open(chrome, index, width=1280, bridge=BRIDGE):
    page = chrome.new_page(locale="en-US", viewport={"width": width, "height": 900})
    errors = watch_errors(page)
    page.add_init_script(bridge)
    page.goto(index.as_uri())
    return page, errors


def _shape(page):
    """What a reader sees of the infographic: its text (SVG titles included) and its drawn parts."""
    return page.evaluate("""() => { const ig = document.querySelector('.ig');
      return { text: ig.textContent.replace(/\\s+/g, ' ').trim(),
               parts: ['section', '.ig-slice', '.ig-dot', '.ig-v', '.ig-x', '.ig-tick', 'use.ig-on', 'use.ig-off',
                       'clipPath', '.ig-fill', '.ig-share span', '.ig-steps li', '.ig-facts li']
                 .map((s) => ig.querySelectorAll(s).length),
               dash: Array.from(ig.querySelectorAll('.ig-slice')).map((c) => c.getAttribute('stroke-dasharray')),
               classes: Array.from(ig.querySelectorAll('section')).map((s) => s.className) }; }""")


@pytest.mark.parametrize("files", [{"infographic.md": EVERY_KIND}, dict(source("coffee_infographic"))])
def test_the_pages_own_drawing_is_the_engines(tmp_path, files):
    index = render(tmp_path / "page", "infographic", files, "Test")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page, errors = _open(chrome, index)
            engine = _shape(page)
            page.get_by_role("button", name="✎ Edit").click()
            page.wait_for_timeout(100)
            drawn = _shape(page)
            assert errors == []
        finally:
            chrome.close()
    assert drawn == engine


def test_a_reader_gets_no_editor_and_the_exports_carry_none(tmp_path):
    index = render(tmp_path / "page", "infographic", dict(source("coffee_infographic")), "Coffee")
    html = index.read_text(encoding="utf-8")
    assert 'id="ce-edit"' in html and "CarlEgidEdit" not in html and "CarlEgidInfographic" not in html
    exported = kinds.export("infographic", "html", dict(source("coffee_infographic")), "Coffee").content.decode()
    assert "ce-edit" not in exported and "<script" not in exported
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page, errors = _open(chrome, index, bridge=READER)
            page.wait_for_timeout(200)
            assert page.locator(".ce-bar").count() == 0 and page.evaluate("() => !window.CarlEgidInfographic")
            assert errors == []
        finally:
            chrome.close()


def test_a_blank_infographic_is_written_in_the_page_and_read_back_the_same(tmp_path):
    index = render(tmp_path / "page", "infographic", kinds.blank("infographic", "Water"), "Water")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page, errors = _open(chrome, index)
            first = page.get_by_role("button", name="+ Big numbers")
            first.wait_for()
            assert page.evaluate("() => document.activeElement.getAttribute('data-k')") == "title"   # ready to type
            page.locator('[data-k="subtitle"]').click()
            page.keyboard.type("Where   it goes")
            first.click()
            page.keyboard.type("71%")                                      # the first row's value has the focus
            page.keyboard.press("Tab")
            page.keyboard.type("of the Earth's surface")
            page.keyboard.press("Tab")
            page.keyboard.type("oceans | seas")
            page.keyboard.press("Enter")                                    # Enter in the last field: a new row
            page.keyboard.type("97%")
            page.keyboard.press("Tab")
            page.keyboard.type("is salt water")
            page.get_by_role("button", name="+ Donut chart").click()
            page.keyboard.type("Oceans")
            page.keyboard.press("Tab")
            page.keyboard.type("97")
            page.keyboard.press("Enter")
            page.keyboard.type("Fresh")
            page.keyboard.press("Tab")
            page.keyboard.type("x3")
            assert page.locator('[data-k="b1-i1-value"]').get_attribute("aria-invalid") == "false"
            page.locator('[data-k="b1-i1-value"]').fill("")
            page.locator('[data-k="b1-i1-value"]').click()
            page.keyboard.type("abc")
            assert page.locator('[data-k="b1-i1-value"]').get_attribute("aria-invalid") == "true"
            assert "Not a number" in page.locator(".ige-card").nth(1).inner_text()
            page.locator('[data-k="b1-i1-value"]').fill("3")
            page.locator('[data-k="b1-title"]').click()
            page.keyboard.type("Salt and fresh")
            page.wait_for_timeout(80)
            view = page.locator(".ig")
            assert view.locator("h2").all_inner_texts() == ["Salt and fresh"]
            assert view.locator(".ig-donut-n").text_content() == "97%" and view.locator(".ig-stat").count() == 2
            # the chart becomes a bar chart in place, then moves up (Alt+ArrowUp) and is duplicated
            page.locator('[data-k="b1-kind"]').select_option("bars")
            page.wait_for_timeout(50)
            assert view.locator(".ig-row").count() == 2 and view.locator(".ig-pie").count() == 0
            page.locator('[data-k="b1-title"]').click()
            page.keyboard.press("Alt+ArrowUp")
            assert page.locator('[data-k="b0-title"]').input_value() == "Salt and fresh"
            assert page.evaluate("() => document.activeElement.getAttribute('data-k')") == "b0-title"
            page.locator(".ige-card").first.get_by_role("button", name="Duplicate").click()
            page.wait_for_timeout(50)
            assert view.locator("section").count() == 3
            page.locator(".ige-card").nth(1).get_by_role("button", name="Delete").click()
            assert page.locator(".ige-card").count() == 2
            page.keyboard.press("Control+z")                               # undo the delete, then redo it
            assert page.locator(".ige-card").count() == 3
            page.keyboard.press("Control+y")
            assert page.locator(".ige-card").count() == 2
            page.get_by_role("radio", name="Teal").click()
            page.wait_for_timeout(50)
            assert view.evaluate("(n) => n.style.getPropertyValue('--ig-accent')") == "var(--s6)"
            page.get_by_role("button", name="+ Quote").last.click()
            page.keyboard.type("Water is life")
            page.locator(".ige-card").nth(2).get_by_label("Who said it").fill("a saying")
            view.locator("section").first.click()                          # a block of the view opens in the panel
            assert page.evaluate("() => document.activeElement.getAttribute('data-k')") == "b0-title"
            page.wait_for_timeout(80)
            preview = view.evaluate("(n) => n.textContent")
            page.keyboard.press("Control+s")
            page.wait_for_function("() => window.__published.length > 0")
            change = page.evaluate("() => window.__published[window.__published.length - 1]")
            assert errors == []
        finally:
            chrome.close()
    assert change["files"]["infographic.md"] is None
    saved = json.loads(change["files"]["infographic.json"])
    assert normalize(saved) == saved                                       # read back identically by the engine
    assert infographic.load(change["files"]) == saved
    assert saved["accent"] == "teal" and saved["subtitle"] == "Where it goes" and saved["title"] == "Water"
    assert [b["type"] for b in saved["blocks"]] == ["bars", "stats", "quote"]
    assert saved["blocks"][0]["items"] == [{"label": "Oceans", "value": 97}, {"label": "Fresh", "value": 3}]
    assert saved["blocks"][1]["items"][0] == {"value": "71%", "label": "of the Earth's surface", "note": "oceans | seas"}
    page_html = kinds.render("infographic", {"infographic.json": change["files"]["infographic.json"]}, "Water")
    text = page_html["index.html"].decode()
    assert "Water is life" in text and "of the Earth&#x27;s surface" in text and "ig-bars" in text
    assert " ".join(preview.split()) != ""


@pytest.mark.parametrize("files", [{"infographic.md": EVERY_KIND}, dict(source("coffee_infographic"))])
def test_editing_nothing_saves_what_the_engine_reads(tmp_path, files):
    index = render(tmp_path / "page", "infographic", files, "Test")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page, errors = _open(chrome, index, width=390)
            page.get_by_role("button", name="✎ Edit").click()
            page.locator('[data-k="title"]').click()
            page.keyboard.press("End")
            page.keyboard.type("!")
            page.keyboard.press("Backspace")
            page.get_by_role("button", name="Save").click()
            page.wait_for_function("() => window.__published.length > 0")
            saved = json.loads(page.evaluate("() => window.__published[0].files['infographic.json']"))
            assert page.evaluate("() => document.documentElement.scrollWidth") <= 390
            assert errors == []
        finally:
            chrome.close()
    assert saved == infographic.load(files) and normalize(saved) == saved
    assert parse(files.get("infographic.md", "")) == saved

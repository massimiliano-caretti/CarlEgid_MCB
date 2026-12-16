"""
The timeline kind's in-page editor (assets/timeline_edit.js, timeline_dates.js on assets/edit_core.js), driven in
headless Chrome with real mouse and keyboard events: the page's JavaScript reads dates exactly as timeline_dates.py
does, a blank timeline opens ready to type, an event's date is checked as it is typed, the timeline beside the panel
is drawn again live, Save publishes timeline.md, and the published source reads back and renders the same.
"""

from __future__ import annotations

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.examples import source
from engine.assistant.artifacts.kinds import timeline
from engine.assistant.artifacts.kinds.timeline_dates import when
from engine.assistant.artifacts.kinds.timeline_text import parse, to_markdown
from tests.support.applice_browser import BRIDGE, browser, render, watch_errors

playwright = pytest.importorskip("playwright.sync_api")

DATES = ["1969", "-44", "44 BC", "44 a.C.", "300 av. J.-C.", "c. 1500", "1500 circa", "1969-07", "07/1969",
         "luglio 1969", "July 20, 1969", "20/07/1969", "20 luglio 1969", "20 de julio de 1969", "1. März 1990",
         "1914–1918", "1914-18", "dal 1914 al 1918", "1939 to 1945", "753 a.C. – 476 d.C.", "XV secolo",
         "15th century", "anni '60", "1960s", "公元前221年", "1914/1918", "200 π.Χ.", "1812 – 1815", "hello",
         "20 luglio", "", "the 13 colonies", "1969-13", "13/1969", "1969-02-30", "5 v. Chr.", "1. Jahrhundert",
         "ca. 1000 – 1100", "1990s", "from 1066 to 1087"]


def _python(text: str):
    found = when(text)
    return None if found is None else {"start": found[0], "end": found[1], "approx": found[2]}


def test_the_page_reads_dates_as_the_kind_does(tmp_path):
    index = render(tmp_path / "page", "timeline", dict(source("space_race_timeline")), "T")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page = chrome.new_page()
            page.add_init_script(BRIDGE)
            page.goto(index.as_uri())
            page.wait_for_function("() => window.CarlEgidDates")
            found = page.evaluate("(dates) => dates.map((d) => window.CarlEgidDates.when(d))", DATES)
        finally:
            chrome.close()
    assert found == [_python(text) for text in DATES]


def test_a_blank_timeline_opens_ready_to_type_and_draws_the_events_live(tmp_path):
    index = render(tmp_path / "page", "timeline", kinds.blank("timeline", "Inventions"), "Inventions")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page = chrome.new_page(locale="en-US", viewport={"width": 1280, "height": 800})
            errors = watch_errors(page)
            page.add_init_script(BRIDGE)
            page.goto(index.as_uri())
            add = page.get_by_role("button", name="+ Add an event")
            add.wait_for()
            add.click()
            page.keyboard.type("1876")
            page.keyboard.press("Tab")
            page.keyboard.press("Tab")                             # past the duplicate / delete buttons
            page.keyboard.press("Tab")
            page.keyboard.type("Telephone")
            page.locator('[data-k="e0-cat"]').click()
            page.keyboard.type("Communication")
            page.locator('[data-k="e0-tags"]').click()
            page.keyboard.type("voice wires")
            page.get_by_role("button", name="+ Add an event").click()
            page.keyboard.type("1903 | not a date")
            assert page.locator('[data-k="e0-when"]').get_attribute("aria-invalid") == "true"
            assert "Write a date such as" in page.locator(".te-card").first.inner_text()
            page.locator('[data-k="e0-when"]').fill("")
            page.locator('[data-k="e0-when"]').click()
            page.keyboard.type("c. 1903 – 1905")
            assert page.locator('[data-k="e0-when"]').get_attribute("aria-invalid") == "false"
            page.locator('[data-k="e0-title"]').click()
            page.keyboard.type("Flights | early")
            page.locator('[data-k="e0-text"]').click()
            page.keyboard.type("The #1 aim was to fly")
            page.wait_for_timeout(100)
            view = page.locator(".tl")                             # the live view, in time order
            assert view.locator(".tl-ev h2").all_inner_texts() == ["Telephone", "Flights | early"]
            assert view.locator(".tl-axis .tl-pt").count() == 1 and view.locator(".tl-axis .tl-bar").count() == 1
            page.keyboard.press("Control+z")
            assert page.locator('[data-k="e0-text"]').input_value() == ""
            page.keyboard.press("Control+y")
            assert page.locator('[data-k="e0-text"]').input_value() == "The #1 aim was to fly"
            view.locator(".tl-axis .tl-pt").click()                # an event of the view opens in the panel
            assert page.evaluate("() => document.activeElement.getAttribute('data-k')") == "e1-title"
            page.keyboard.press("Control+s")
            page.wait_for_function("() => window.__published.length > 0")
            change = page.evaluate("() => window.__published[0]")
            assert errors == []
        finally:
            chrome.close()
    text = change["files"]["timeline.md"]
    data = parse(text)
    assert data["title"] == "Inventions" and data["categories"] == ["Communication"]
    flight, phone = data["events"][1], data["events"][0]
    assert flight["approx"] and flight["end"] == {"y": 1905, "m": None, "d": None}
    assert flight["title"] == "Flights ｜ early" and flight["text"] == "The ＃1 aim was to fly" and flight["tags"] == []
    assert phone["tags"] == ["voice", "wires"] and phone["category"] == "Communication"
    assert parse(to_markdown(data)) == data
    page_html = kinds.render("timeline", {"timeline.md": text}, "Inventions")["index.html"].decode()
    assert "Telephone" in page_html and "tl-period" in page_html
    assert kinds.export("timeline", "csv", {"timeline.md": text}, "T").content.decode().count("\n") == 3


def test_editing_an_example_on_a_phone_keeps_every_other_event(tmp_path):
    files = dict(source("space_race_timeline"))
    before = timeline.load(files)
    index = render(tmp_path / "page", "timeline", files, "T")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page = chrome.new_page(locale="en-US", viewport={"width": 390, "height": 800}, has_touch=True)
            errors = watch_errors(page)
            page.add_init_script(BRIDGE)
            page.goto(index.as_uri())
            page.get_by_role("button", name="✎ Edit").tap()
            page.locator('[data-k="e0-title"]').tap()
            page.keyboard.press("End")
            page.keyboard.type(" (1903)")
            page.locator(".te-card").nth(1).get_by_role("button", name="Delete").tap()
            page.get_by_role("button", name="Done").tap()
            page.wait_for_function("() => window.__published.length > 0")
            change = page.evaluate("() => window.__published[0]")
            assert page.locator(".ce-host").is_hidden() and errors == []
        finally:
            chrome.close()
    after = parse(change["files"]["timeline.md"])
    assert after["events"][0]["title"] == "Tsiolkovsky's rocket equation (1903)"
    assert after["events"][1:] == before["events"][2:]
    assert after["subtitle"] == before["subtitle"] and after["categories"] == before["categories"]

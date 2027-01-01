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


def _png_file(tmp_path):
    image = pytest.importorskip("PIL.Image")
    path = tmp_path / "pad.png"
    image.new("RGB", (80, 60), (220, 120, 30)).save(path, "PNG")
    return path


FILES = BRIDGE.replace("selection: function", "files: { add: function (file) { window.__added = file.name; "
                       "return Promise.resolve({ id: 'pic7', url: '/a/art1/_assets/pic7' }); } },\n  selection: function")


@pytest.mark.parametrize("bridge, stored", [(BRIDGE, False), (FILES, True)])
def test_a_picture_with_its_alt_text_and_a_link_are_added_and_saved(tmp_path, bridge, stored):
    picture = _png_file(tmp_path)
    index = render(tmp_path / "page", "timeline", {"timeline.md": "# Pads\n1957 | Sputnik | The first\n"}, "Pads")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page = chrome.new_page(locale="en-US", viewport={"width": 1280, "height": 900})
            errors = watch_errors(page)
            page.add_init_script(bridge)
            page.goto(index.as_uri())
            page.get_by_role("button", name="✎ Edit").click()
            with page.expect_file_chooser() as chosen:
                page.get_by_role("button", name="+ Add a picture").click()
            chosen.value.set_files(str(picture))
            alt = page.locator('[data-k="e0-alt"]')
            alt.wait_for()
            assert page.evaluate("() => document.activeElement.getAttribute('data-k')") == "e0-alt"
            assert "Describe the picture for those who cannot see it" in page.locator(".te-card").inner_text()
            assert alt.get_attribute("aria-invalid") == "true"
            page.get_by_role("button", name="Done").click()                       # waits for the alt text
            assert page.locator(".ce-host").is_visible()
            alt.click()
            page.keyboard.type("A **silver** ball with four antennas")
            page.locator('[data-k="e0-link"]').click()
            page.keyboard.type("example.org")
            assert "Write a whole address, starting with https://" in page.locator(".te-card").inner_text()
            page.locator('[data-k="e0-link"]').fill("https://en.wikipedia.org/wiki/Sputnik_1")
            page.locator('[data-k="e0-link"]').dispatch_event("input")
            page.wait_for_timeout(100)
            view = page.locator(".tl")                                            # the live view shows them
            assert view.locator(".tl-list .tl-pic img").count() == 1
            assert view.locator(".tl-list .tl-link a").inner_text() == "en.wikipedia.org ↗"
            page.keyboard.press("Control+s")
            page.wait_for_function("() => window.__published.length > 0")
            change = page.evaluate("() => window.__published[window.__published.length - 1]")
            assert errors == []
        finally:
            chrome.close()
    event = parse(change["files"]["timeline.md"])["events"][0]
    assert event["alt"] == "A silver ball with four antennas" and event["link"] == "https://en.wikipedia.org/wiki/Sputnik_1"
    if stored:
        assert event["image"] == "/a/art1/_assets/pic7"                           # the asset store's address
    else:
        assert event["image"].startswith("data:image/png;base64,")               # no store: it rides in the source
    assert to_markdown(parse(change["files"]["timeline.md"])) == change["files"]["timeline.md"]


def test_the_page_writes_timeline_md_as_the_kind_does(tmp_path):
    text = ("# T\nSub\n1957 | Sputnik | first #space\n![A ball (round)](/a/x1/_assets/p1)\n<https://example.org/a?b=1>\n"
            "## Moon\n1969-07-20 | Apollo 11\n<https://nasa.gov>\nc. 1500 | Old\n![](data:image/png;base64,iVBORw0KGgo=)\n")
    data = parse(text)
    index = render(tmp_path / "page", "timeline", {"timeline.md": text}, "T")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page = chrome.new_page()
            page.add_init_script(BRIDGE)
            page.goto(index.as_uri())
            page.wait_for_function("() => window.CarlEgidTimelineText")
            written = page.evaluate("(d) => window.CarlEgidTimelineText.markdown(d)", data)
        finally:
            chrome.close()
    assert written == to_markdown(data) and parse(written) == data

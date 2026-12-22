"""
The concept map edited in the page by its owner, in headless Chrome with a real mouse, keyboard and finger: Tab adds
a sub-idea, Enter an idea beside it, F2 renames, Delete removes and Ctrl+Z brings it back, Alt+arrows and a drag
move an idea, the colour buttons paint it, Ctrl+S publishes conceptmap.md through the bridge and that source reads
back (kinds/conceptmap_text.parse) as the tree on screen. A reader gets today's read-only page (no editor code runs);
every viewer finds ideas (Ctrl+F) and downloads the whole map as SVG / PNG.
"""

from __future__ import annotations

import json

import pytest

from engine.assistant.artifacts.examples import BY_NAME, source
from engine.assistant.artifacts.kinds.conceptmap_text import parse
from tests.support.applice_browser import BRIDGE, browser, render, watch_errors

playwright = pytest.importorskip("playwright.sync_api")

READER = BRIDGE.replace('role: "owner"', 'role: "viewer"')


def _page(chrome, index, bridge=BRIDGE, width=1280, **options):
    context = chrome.new_context(viewport={"width": width, "height": 820}, reduced_motion="reduce", accept_downloads=True,
                                 locale="en-US", **options)
    page = context.new_page()
    errors = watch_errors(page)
    if bridge:
        page.add_init_script(bridge)
    page.goto(index.as_uri())
    page.wait_for_selector(".cm-n")
    return page, errors


def _click_node(page, text):
    page.locator(".cm-n", has_text=text).first.click()


def _texts(node):
    return [node["text"], node.get("colour"), [_texts(child) for child in node["children"]]]


def _tree(page):
    return json.loads(page.evaluate("() => JSON.stringify(window.CarlEgidMap.data.root)"))


@pytest.fixture
def index(tmp_path):
    example = BY_NAME["water_cycle_map"]
    return render(tmp_path / "page", example.kind, source(example.name), example.title)


def test_the_owner_edits_the_map_with_keys_and_saves_its_source(index):
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page, errors = _page(chrome, index)
            page.wait_for_selector(".cm-edit")
            page.locator(".cm-fit").click()                          # the whole map in view: every idea at hand
            _click_node(page, "Precipitation")
            page.keyboard.press("Tab")                               # a sub-idea, renamed at once
            page.wait_for_selector(".cm-field")
            page.keyboard.type("Sleet")
            page.keyboard.press("Enter")
            page.keyboard.press("Enter")                             # an idea beside it
            page.keyboard.type("Drizzle")
            page.keyboard.press("Enter")
            tree = _tree(page)
            rain = next(child for child in tree["children"] if child["text"] == "Precipitation")
            assert [child["text"] for child in rain["children"]] == ["Rain", "Snow", "Hail", "Sleet", "Drizzle"]
            page.keyboard.press("F2")                                # rename the selected idea
            page.keyboard.press("Control+a")
            page.keyboard.type("Fine drizzle:")
            page.keyboard.press("Enter")
            page.keyboard.press("Alt+ArrowUp")                       # before Sleet
            rain = next(child for child in _tree(page)["children"] if child["text"] == "Precipitation")
            assert [child["text"] for child in rain["children"]][-2:] == ["Fine drizzle", "Sleet"]
            page.keyboard.press("Delete")
            assert "Fine drizzle" not in json.dumps(_tree(page))
            assert "Deleted" in page.locator(".cm-edit .office-status").inner_text()
            page.keyboard.press("Control+z")
            assert "Fine drizzle" in json.dumps(_tree(page))
            page.keyboard.press("Control+y")
            assert "Fine drizzle" not in json.dumps(_tree(page))
            page.keyboard.press("Control+z")
            _click_node(page, "Condensation")
            page.locator(".cm-paint").click()
            page.locator('.cm-swatch[data-colour="8"]').click()       # red, for it and its sub-ideas
            assert "cm-b8" in page.locator(".cm-n", has_text="Vapour cools").first.get_attribute("class")
            assert page.locator(".office-dot.on").count() == 1
            page.keyboard.press("Control+s")
            page.wait_for_function("() => window.__published.length === 1")
            published = page.evaluate("() => window.__published[0]")
            text = published["files"]["conceptmap.md"]
            assert "- Condensation {colour: red}" in text
            assert _texts(parse(text)["root"]) == _texts(_tree(page))  # the source reads back as the map on screen
            assert page.locator(".office-dot.on").count() == 0
            assert errors == []
        finally:
            chrome.close()


@pytest.mark.parametrize("width", [1280, 390])
def test_a_drag_moves_an_idea_into_another(index, width):
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page, errors = _page(chrome, index, width=width, has_touch=width < 600)
            page.wait_for_selector(".cm-edit")
            page.locator(".cm-fit").click()
            hail = page.locator(".cm-n", has_text="Hail").first.bounding_box()
            target = page.locator(".cm-n", has_text="Condensation").first.bounding_box()
            page.mouse.move(hail["x"] + hail["width"] / 2, hail["y"] + hail["height"] / 2)
            page.mouse.down()
            page.mouse.move(target["x"] + target["width"] / 2, target["y"] + target["height"] / 2, steps=8)
            page.mouse.up()
            tree = _tree(page)
            condensation = next(child for child in tree["children"] if child["text"] == "Condensation")
            assert condensation["children"][-1]["text"] == "Hail"
            if width < 600:                                       # a finger on the toolbar adds a sub-idea
                page.locator(".cm-add-child").tap()
                page.wait_for_selector(".cm-field")
                page.keyboard.press("Escape")
            assert errors == []
        finally:
            chrome.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_a_reader_keeps_the_read_only_page_and_finds_ideas(index, scheme):
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page, errors = _page(chrome, index, bridge=READER, color_scheme=scheme)
            page.wait_for_timeout(150)
            assert page.locator(".cm-edit").count() == 0
            assert page.evaluate("() => !window.CarlEgidMap.editing && !window.CarlEgidOffice")
            _click_node(page, "Collection")                       # a click still folds a branch
            assert page.locator(".cm-n", has_text="Groundwater").count() == 0
            page.keyboard.press("Control+f")
            assert page.evaluate("() => document.activeElement.classList.contains('cm-find')")
            page.keyboard.type("aquifer")
            assert page.locator(".cm-find-count").inner_text() == "1 of 1"
            hit = page.locator(".cm-n.cm-hit-now")
            assert "Aquifers" in hit.text_content()                # its folded branch opened
            stage, box = page.locator(".cm-stage").bounding_box(), hit.bounding_box()
            assert abs((box["x"] + box["width"] / 2) - (stage["x"] + stage["width"] / 2)) < 40
            page.keyboard.press("Escape")
            assert page.locator(".cm-hit").count() == 0
            assert errors == []
        finally:
            chrome.close()


def test_the_whole_map_downloads_as_svg_and_png(index):
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page, errors = _page(chrome, index, bridge=None)
            page.locator(".cm-close-all").click()                  # folded on screen, whole in the image
            for kind in ("svg", "png"):
                page.locator(".cm-export summary").click()
                with page.expect_download() as caught:
                    page.locator(f'[data-export="{kind}"]').click()
                data = open(caught.value.path(), "rb").read()
                if kind == "svg":
                    text = data.decode("utf-8")
                    assert text.startswith("<svg") and ">Groundwater<" in text and "Aquifers" in text and "var(" not in text
                else:
                    assert data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) > 5000
            assert errors == []
        finally:
            chrome.close()

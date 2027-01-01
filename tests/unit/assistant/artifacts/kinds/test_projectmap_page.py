"""
The project map's page in headless Chrome with a real mouse, keyboard and finger: a file's details panel shows its
first lines (the scan's "h"), the whole map downloads as an SVG and a PNG picture (its colours written out, no CSS
variable left), and the page says how to read the folder again from the chat; at 1280 and 390 px, light and dark,
with no page error.
"""

from __future__ import annotations

import pytest

from engine.assistant.artifacts.examples import BY_NAME, source
from tests.support.applice_browser import browser, render, watch_errors

playwright = pytest.importorskip("playwright.sync_api")


def _page(chrome, index, width=1280, **options):
    context = chrome.new_context(viewport={"width": width, "height": 820}, reduced_motion="reduce", accept_downloads=True,
                                 locale="en-US", has_touch=width < 500, **options)
    page = context.new_page()
    errors = watch_errors(page)
    page.goto(index.as_uri())
    page.wait_for_selector(".pm-n")
    return page, errors


@pytest.fixture
def index(tmp_path):
    example = BY_NAME["weather_station_map"]
    return render(tmp_path / "page", example.kind, source(example.name), example.title)


@pytest.mark.parametrize("width, scheme", [(1280, "light"), (390, "dark")])
def test_a_file_shows_its_first_lines(index, width, scheme):
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page, errors = _page(chrome, index, width, color_scheme=scheme)
            assert "ask CarlEgid in the chat" in page.locator(".pm-refresh").inner_text()
            page.locator(".pm-open-all").click()
            node = page.locator(".pm-n", has_text="cli.py").first
            if width < 500:
                node.scroll_into_view_if_needed()
                box = node.bounding_box()
                page.touchscreen.tap(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
            else:
                node.click()
            lines = page.locator(".pm-panel .pm-lines code")
            lines.wait_for()
            assert lines.inner_text().split("\n")[1] == "import argparse"
            assert page.locator(".pm-panel .pm-lines").evaluate("node => node.open") is True
            page.keyboard.press("Escape")                              # the keys reach another file's lines
            page.locator(".pm-n", has_text="config.py").first.focus()
            page.keyboard.press("Enter")
            page.wait_for_function("() => (document.querySelector('.pm-panel .pm-lines code') || {}).textContent"
                                   " && document.querySelector('.pm-panel .pm-lines code').textContent.includes('tomllib')")
            colour = page.locator(".pm-panel .pm-lines pre").evaluate("node => getComputedStyle(node).color")
            background = page.locator(".pm-panel .pm-lines pre").evaluate("node => getComputedStyle(node).backgroundColor")
            assert colour != background
            assert page.evaluate("() => document.documentElement.scrollWidth") <= width
            # a file the scan gave no lines for has no empty box
            page.locator(".pm-n", has_text="bme280.py").first.focus()
            page.keyboard.press("Enter")
            page.wait_for_function("() => document.querySelector('.pm-panel').textContent.includes('bme280')")
            assert page.locator(".pm-panel .pm-lines").count() == 0
            assert errors == []
        finally:
            chrome.close()


@pytest.mark.parametrize("width, scheme", [(1280, "dark"), (390, "light")])
def test_the_whole_map_downloads_as_svg_and_png(index, width, scheme):
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page, errors = _page(chrome, index, width, color_scheme=scheme)
            page.locator(".pm-open-all").click()
            page.locator(".pm-zoom-in").click()                         # zoomed on screen, whole in the picture
            for kind in ("svg", "png"):
                page.locator(".pm-export summary").click()
                with page.expect_download() as caught:
                    page.locator(f'.pm-export [data-export="{kind}"]').click()
                data = open(caught.value.path(), "rb").read()
                assert caught.value.suggested_filename.endswith("." + kind)
                if kind == "svg":
                    text = data.decode("utf-8")
                    assert text.startswith("<svg") and "var(" not in text and 'class="' not in text
                    for name in ("cli.py", "forecast.py", "gauge.js"):
                        assert f">{name}<" in text
                    assert "Weather station" in text.split("</title>")[0]
                else:
                    assert data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) > 5000
                assert not page.locator(".pm-export").evaluate("node => node.open")
            assert errors == []
        finally:
            chrome.close()


def test_the_keyboard_opens_the_download_menu(index):
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page, errors = _page(chrome, index)
            page.locator(".pm-export summary").focus()
            page.keyboard.press("Enter")
            assert page.locator(".pm-export").evaluate("node => node.open")
            page.keyboard.press("Tab")
            with page.expect_download() as caught:
                page.keyboard.press("Enter")
            assert caught.value.suggested_filename.endswith(".svg")
            assert errors == []
        finally:
            chrome.close()

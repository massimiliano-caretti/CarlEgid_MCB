"""
Downloads from an AppliCE framed as the interface frames it, driven with a real mouse in headless Chrome: in a frame
whose sandbox has no allow-downloads (another account's page; the interface marks it #carlegid-downloads=off) the
page says the download cannot happen, never "Downloaded", and keeps its unsaved state; in a frame that allows them
(an example shown large) the file is saved. The Mermaid page's SVG is the portable drawing (light colours, text
labels, no foreignObject) and its PNG a real PNG; its zoom and fit buttons work.
"""

from __future__ import annotations

import json

import pytest

from engine.assistant.artifacts.kinds.page_text import NO_DOWNLOAD
from tests.support.applice_browser import browser, framed, render, serve_folder

playwright = pytest.importorskip("playwright.sync_api")
BLOCKED, ALLOWED = "allow-scripts", "allow-scripts allow-downloads"
DIAGRAM = {"diagram.mmd": "flowchart LR\n  A[Sign in] --> B{Password right?}\n  B -->|yes| C[Home]\n  B -->|no| A\n"}


def _downloads(page) -> list:
    seen: list = []
    page.on("download", lambda download: seen.append(download))
    return seen


def test_the_whiteboard_save_says_it_cannot_download_in_a_blocked_frame(tmp_path):
    render(tmp_path / "board", "whiteboard", {"board.json": json.dumps({"items": []})}, "Board")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            context = chrome.new_context(accept_downloads=True, locale="en-US")
            serve_folder(context, tmp_path / "board")
            page, frame = framed(context, "http://art.test/#carlegid-downloads=off", BLOCKED)
            seen = _downloads(page)
            frame.locator('[data-act="tool-rect"]').click()
            box = frame.locator(".board-svg").bounding_box()
            page.mouse.move(box["x"] + 200, box["y"] + 200)
            page.mouse.down()
            page.mouse.move(box["x"] + 360, box["y"] + 300, steps=5)
            page.mouse.up()
            assert "on" in frame.locator(".office-dot").get_attribute("class").split()
            frame.locator('[data-act="save"]').click()
            page.wait_for_timeout(600)
            assert frame.locator(".office-status").inner_text() == NO_DOWNLOAD
            assert "on" in frame.locator(".office-dot").get_attribute("class").split()     # still unsaved
            assert seen == []

            page, frame = framed(context, "http://art.test/", ALLOWED, host="http://host2.test/")
            frame.locator('[data-act="tool-rect"]').click()
            box = frame.locator(".board-svg").bounding_box()
            page.mouse.move(box["x"] + 200, box["y"] + 200)
            page.mouse.down()
            page.mouse.move(box["x"] + 360, box["y"] + 300, steps=5)
            page.mouse.up()
            with page.expect_download(timeout=5000) as saved:
                frame.locator('[data-act="save"]').click()
            assert saved.value.suggested_filename == "board.json"
            assert "board.json" in frame.locator(".office-status").inner_text()
        finally:
            chrome.close()


def test_the_mermaid_page_downloads_a_portable_svg_and_a_png_and_zooms(tmp_path):
    render(tmp_path / "diagram", "mermaid", DIAGRAM, "Sign in")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            context = chrome.new_context(accept_downloads=True, color_scheme="dark", locale="en-US")
            serve_folder(context, tmp_path / "diagram")
            page, frame = framed(context, "http://art.test/", ALLOWED)
            frame.locator("#diagram svg").wait_for(timeout=15000)
            assert "foreignObject" in frame.locator("#diagram").inner_html()           # the page itself: HTML labels
            with page.expect_download(timeout=10000) as saved:
                frame.locator('[data-action="svg"]').click()
            svg = open(saved.value.path(), encoding="utf-8").read()
            assert svg.lstrip().startswith("<svg") and "foreignObject" not in svg
            assert "Home" in svg and "Password" in svg and 'width="' in svg
            assert "#1f2020" not in svg.lower() and "#333" in svg.lower()                # Mermaid's default (light) theme
            with page.expect_download(timeout=10000) as saved:
                frame.locator('[data-action="png"]').click()
            assert saved.value.suggested_filename.endswith(".png")
            assert open(saved.value.path(), "rb").read(8) == b"\x89PNG\r\n\x1a\n"

            level = frame.locator(".zoom-level")
            frame.locator('[data-action="zoom-in"]').click()
            frame.locator('[data-action="zoom-in"]').click()
            assert level.inner_text() == "156%"
            box = frame.locator("#diagram").bounding_box()
            before = frame.locator("#diagram svg").bounding_box()
            page.mouse.move(box["x"] + box["width"] / 2, box["y"] + 100)
            page.mouse.down()
            page.mouse.move(box["x"] + box["width"] / 2 + 80, box["y"] + 140, steps=4)
            page.mouse.up()
            after = frame.locator("#diagram svg").bounding_box()               # the drawing moved with the pointer
            assert (round(after["x"] - before["x"]), round(after["y"] - before["y"])) == (80, 40)
            frame.locator('[data-action="fit"]').click()
            assert level.inner_text() == "100%"
            drawing = frame.locator("#diagram svg").bounding_box()
            assert drawing["width"] <= box["width"] + 1 and drawing["height"] <= box["height"] + 1

            page, frame = framed(context, "http://art.test/#carlegid-downloads=off", BLOCKED, host="http://host2.test/")
            frame.locator("#diagram svg").wait_for(timeout=15000)
            seen = _downloads(page)
            frame.locator('[data-action="svg"]').click()
            page.wait_for_timeout(500)
            assert frame.locator(".diagram-note").is_visible() and seen == []
            assert frame.locator(".diagram-note").inner_text() == NO_DOWNLOAD
        finally:
            chrome.close()


def test_the_bridge_reads_the_mark_and_takes_it_out_of_the_address(tmp_path):
    from engine.assistant.artifacts.runtime import bridge
    page_file = tmp_path / "index.html"
    page_file.write_text(bridge.inject("<!doctype html><html><head></head><body><p>x</p></body></html>", "page"))
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page = chrome.new_page()
            page.goto(page_file.as_uri() + "#carlegid-bridge=" + "n" * 24 + "&carlegid-downloads=off")
            assert page.evaluate("() => window.carlegid.downloads") is False
            assert "carlegid-downloads" not in page.evaluate("() => location.hash")
            page = chrome.new_page()
            page.goto(page_file.as_uri() + "#carlegid-bridge=" + "m" * 24)
            assert page.evaluate("() => window.carlegid.downloads") is True
        finally:
            chrome.close()

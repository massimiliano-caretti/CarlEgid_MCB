"""
The shipped audio summary in headless Chrome, served by the engine's own route: it seeks (byte ranges, 206: +10 s, a
chapter and the waveform move the player instead of starting it again from 0), and its download link saves the mp3
(?download=1, an attachment) without replacing the page, or, in a frame whose sandbox starts no download, says so.
The browser's requests go to the FastAPI TestClient through Playwright's routing: no port is opened.
"""

from __future__ import annotations

import pytest

from engine.assistant.artifacts.kinds.page_text import NO_DOWNLOAD
from tests.support.applice_browser import browser, framed, watch_errors
from tests.unit.api.test_web_contracts_owner_devices import _client

playwright = pytest.importorskip("playwright.sync_api")
FORWARDED = ("range", "if-range", "if-none-match")


def _serve(context, client):
    def handle(route):
        request = route.request
        path = request.url.split("http://testserver", 1)[1]
        headers = {name: value for name, value in request.headers.items() if name in FORWARDED}
        answer = client.get(path, headers={**headers, "Accept-Encoding": "identity"}, follow_redirects=False)
        kept = {name: value for name, value in answer.headers.items()
                if name not in ("content-length", "content-encoding", "transfer-encoding")}
        route.fulfill(status=answer.status_code, headers=kept, body=answer.content)
    context.route("http://testserver/**", handle)


def test_the_audio_summary_seeks(isolated_settings):
    with _client() as client, playwright.sync_playwright() as p:
        chrome = browser(p, ("--autoplay-policy=no-user-gesture-required",))
        try:
            context = chrome.new_context(viewport={"width": 1280, "height": 800})
            _serve(context, client)
            page = context.new_page()
            errors = watch_errors(page)
            page.goto("http://testserver/a/_example/water_cycle_audio/")
            page.wait_for_function("() => document.querySelector('.as-audio').readyState >= 1", timeout=10000)
            at = "() => document.querySelector('.as-audio').currentTime"
            page.locator(".as-play").click()
            page.wait_for_function("() => document.querySelector('.as-audio').currentTime > 0.3", timeout=10000)
            page.locator(".as-fwd").click()
            page.wait_for_function("() => document.querySelector('.as-audio').currentTime > 9", timeout=5000)
            chapters = page.locator(".as-chap")
            last = chapters.nth(chapters.count() - 1)
            last.click()
            page.wait_for_timeout(400)
            assert page.evaluate(at) > 20
            box = page.locator(".as-wave").bounding_box()
            page.mouse.click(box["x"] + box["width"] * 0.5, box["y"] + box["height"] / 2)
            page.wait_for_timeout(400)
            duration = page.evaluate("() => document.querySelector('.as-audio').duration")
            assert abs(page.evaluate(at) - duration / 2) < duration * 0.15
            assert errors == []
        finally:
            chrome.close()


def test_the_download_link_saves_the_audio_and_never_replaces_the_page(isolated_settings):
    example = "http://testserver/a/_example/water_cycle_audio/"
    with _client() as client, playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            context = chrome.new_context(accept_downloads=True, locale="en-US")
            _serve(context, client)
            page, frame = framed(context, example, "allow-scripts allow-downloads", host="http://testserver/_host/")   # frame-ancestors: this host
            frame.locator(".as-dl").wait_for(timeout=10000)
            with page.expect_download(timeout=10000) as saved:
                frame.locator(".as-dl").click()
            assert saved.value.suggested_filename == "summary.mp3"
            assert open(saved.value.path(), "rb").read(3) in (b"ID3", b"\xff\xfb", b"\xff\xf3")
            page.wait_for_timeout(300)
            assert page.frames[1].url == example and frame.locator(".as-play").count() == 1

            page, frame = framed(context, example + "#carlegid-downloads=off", "allow-scripts", host="http://testserver/_host2/")
            frame.locator(".as-dl").wait_for(timeout=10000)
            seen = []
            page.on("download", lambda download: seen.append(download))
            frame.locator(".as-dl").click()
            page.wait_for_timeout(500)
            assert frame.locator(".as-nodl").inner_text() == NO_DOWNLOAD and seen == []
            assert page.frames[1].url.startswith(example) and frame.locator(".as-play").count() == 1
        finally:
            chrome.close()

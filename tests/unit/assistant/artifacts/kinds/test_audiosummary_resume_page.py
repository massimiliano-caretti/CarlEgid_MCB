"""
The audio summary keeps each viewer's place and gives its subtitles: in headless Chrome with real clicks, a pause
keeps the position in the bridge's per-viewer storage (the browser's own storage when the page is opened alone), the
next visit starts there and says so ("Start from the beginning" goes back), the speed goes from 0.75x to 2x, and the
subtitles download as WebVTT, one cue a sentence; the vtt export says the same.
"""

from __future__ import annotations

import re

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.examples import BY_NAME, source
from engine.assistant.artifacts.kinds import audiosummary
from engine.assistant.artifacts.kinds.audiosummary_text import parse, sentences
from tests.support.applice_browser import BRIDGE, browser, render, watch_errors

playwright = pytest.importorskip("playwright.sync_api")
STAMP = re.compile(r"^\d\d:\d\d:\d\d\.\d{3} --> \d\d:\d\d:\d\d\.\d{3}$")


def _example():
    example = BY_NAME["water_cycle_audio"]
    return example, source(example.name)


def test_the_subtitles_have_one_cue_a_sentence_in_order():
    example, files = _example()
    text = audiosummary.subtitles(files)
    assert text.startswith("WEBVTT\n\n1\n")
    stamps = [line for line in text.splitlines() if "-->" in line]
    spoken = sentences(parse(files["audiosummary.md"].decode() if isinstance(files["audiosummary.md"], bytes)
                             else files["audiosummary.md"]))
    assert len(stamps) == len(spoken) and all(STAMP.match(line) for line in stamps)
    assert spoken[0] in text and spoken[-1] in text
    exported = kinds.export("audiosummary", "vtt", files, "Water cycle")
    assert exported.ok and exported.filename == "Water_cycle.vtt" and exported.content.decode() == text
    stale = {**files, "audiosummary.md": "# Other\n\n## A\nA different text now.\n"}
    assert not kinds.export("audiosummary", "vtt", stale, "x").ok
    assert audiosummary.KIND.capabilities == {"storage": True}


def _open(chrome, index, scripts=(), width=1280):
    page = chrome.new_page(viewport={"width": width, "height": 800}, locale="en-US", accept_downloads=True)
    errors = watch_errors(page)
    for script in scripts:
        page.add_init_script(script)
    page.goto(index.as_uri())
    page.wait_for_function("() => document.querySelector('.as-audio').readyState >= 1")
    return page, errors


def _seek_and_pause(page, share=0.6):
    page.locator(".as-play").click()
    page.wait_for_function("() => !document.querySelector('.as-audio').paused")
    box = page.locator(".as-wave").bounding_box()
    page.mouse.click(box["x"] + box["width"] * share, box["y"] + box["height"] / 2)
    page.locator(".as-play").click()
    page.wait_for_function("() => document.querySelector('.as-audio').paused")
    return page.evaluate("() => document.querySelector('.as-audio').currentTime")


@pytest.mark.parametrize("width", [1280, 390])
def test_a_viewer_continues_where_he_stopped_through_the_bridge(tmp_path, width):
    example, files = _example()
    index = render(tmp_path / "page", example.kind, files, example.title)
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page, errors = _open(chrome, index, (BRIDGE,), width)
            at = _seek_and_pause(page)
            kept = page.evaluate("() => window.__store['audiosummary-position']")
            assert kept["sig"] and abs(kept["at"] - at) < 1 and at > 10
            assert errors == []
            page.close()
            again, errors = _open(chrome, index, (BRIDGE, "window.__store['audiosummary-position'] = "
                                                          f"{{sig: '{kept['sig']}', at: {kept['at']}}};"), width)
            again.wait_for_selector(".as-resume:not([hidden])")
            assert "where you stopped" in again.locator(".as-resume").inner_text()
            assert abs(again.evaluate("() => document.querySelector('.as-audio').currentTime") - kept["at"]) < 0.5
            again.locator(".as-restart").click()
            assert again.evaluate("() => document.querySelector('.as-audio').currentTime") < 0.5
            assert again.evaluate("() => window.__store['audiosummary-position'].at") == 0
            stale, _ = _open(chrome, index, (BRIDGE, "window.__store['audiosummary-position'] = {sig: 'old', at: 30};"),
                             width)
            stale.wait_for_timeout(200)
            assert stale.locator(".as-resume").is_hidden()            # another script: not applied
            assert errors == []
        finally:
            chrome.close()


def test_alone_the_page_keeps_the_place_in_the_browser_and_saves_subtitles(tmp_path):
    example, files = _example()
    index = render(tmp_path / "page", example.kind, files, example.title)
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            context = chrome.new_context(viewport={"width": 1280, "height": 800}, locale="en-US", accept_downloads=True)
            page = context.new_page()
            errors = watch_errors(page)
            page.goto(index.as_uri())
            page.wait_for_function("() => document.querySelector('.as-audio').readyState >= 1")
            at = _seek_and_pause(page, 0.4)
            page.reload()
            page.wait_for_selector(".as-resume:not([hidden])")
            assert abs(page.evaluate("() => document.querySelector('.as-audio').currentTime") - at) < 1
            speeds = page.locator(".as-speed option").evaluate_all("(all) => all.map((o) => Number(o.value))")
            assert min(speeds) == 0.75 and max(speeds) == 2
            page.locator(".as-speed select").select_option("1.5")
            assert page.evaluate("() => document.querySelector('.as-audio').playbackRate") == 1.5
            with page.expect_download() as caught:
                page.locator(".as-vtt").click()
            text = open(caught.value.path(), encoding="utf-8").read()
            assert text == audiosummary.subtitles(files)              # the page's subtitles are the export's
            assert errors == []
        finally:
            chrome.close()

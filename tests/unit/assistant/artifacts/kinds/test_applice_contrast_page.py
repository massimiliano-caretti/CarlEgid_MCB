"""
Small text that reads at 4.5:1 or more on its own background, measured in headless Chrome on the kinds' pages (the
AppliCE audit of 2026-12-22): the "AI" mark of an audio summary in the dark theme (white on a light violet, 3.1:1),
a dashboard chart's source file name in the light theme (grey on the code grey, 4.2:1) and the voice studio's
round avatar, whose colour comes from the voice's name (white on a light hue, as low as 2.6:1).
"""

from __future__ import annotations

import json

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.examples import BY_NAME, source
from tests.support.applice_browser import BRIDGE, browser, render, watch_errors

playwright = pytest.importorskip("playwright.sync_api")

# the contrast of an element's text against the first opaque background behind it (any CSS colour, through a canvas)
RATIO = """(selector) => {
  const cv = document.createElement('canvas'); cv.width = cv.height = 1; const cx = cv.getContext('2d');
  const rgb = (c) => { cx.clearRect(0, 0, 1, 1); cx.fillStyle = '#000'; cx.fillStyle = c; cx.fillRect(0, 0, 1, 1);
    const d = cx.getImageData(0, 0, 1, 1).data; return [d[0], d[1], d[2], d[3]]; };
  const lum = (c) => { const [r, g, b] = c.slice(0, 3).map(v => { v /= 255; return v <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4; });
    return .2126 * r + .7152 * g + .0722 * b; };
  return [...document.querySelectorAll(selector)].map((e) => {
    let back = e, bg = [0, 0, 0, 0];
    while (back && (bg = rgb(getComputedStyle(back).backgroundColor))[3] < 200) back = back.parentElement;
    if (!back) bg = rgb(getComputedStyle(document.body).backgroundColor);
    const a = lum(rgb(getComputedStyle(e).color)), b = lum(bg);
    return (Math.max(a, b) + .05) / (Math.min(a, b) + .05);
  });
}"""


def _ratios(chrome, index, selector, scheme, script="", prepare=None):
    page = chrome.new_page(viewport={"width": 1280, "height": 860}, color_scheme=scheme, locale="en-US")
    errors = watch_errors(page)
    page.add_init_script(script or BRIDGE)
    page.goto(index.as_uri())
    page.wait_for_timeout(500)
    if prepare:
        prepare(page)
    found = page.evaluate(RATIO, selector)
    page.close()
    assert errors == []
    return found


def test_small_marks_and_names_read_in_both_themes(tmp_path):
    audio, budget = BY_NAME["water_cycle_audio"], BY_NAME["home_budget"]
    pages = {"audio": render(tmp_path / "audio", audio.kind, source(audio.name), audio.title),
             "budget": render(tmp_path / "budget", budget.kind, source(budget.name), budget.title)}
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            for scheme in ("light", "dark"):
                marks = _ratios(chrome, pages["audio"], ".as-ai-icon", scheme)
                assert marks and min(marks) >= 4.5, (scheme, marks)
                names = _ratios(chrome, pages["budget"], ".chart-source code", scheme,
                                prepare=lambda page: page.evaluate(
                                    "document.querySelectorAll('.chart-source').forEach(d => d.open = true)"))
                assert names and min(names) >= 4.5, (scheme, names)
        finally:
            chrome.close()


VOICES = ["kokoro:af_heart", "kokoro:if_sara", "kokoro:im_nicola", "piper:it_IT-paola", "cloned:Nonna", "x:y", "?",
          "kokoro:bf_emma", "kokoro:am_adam", "piper:en_US-lessac", "kokoro:ef_dora", "kokoro:jf_alpha"]


def test_every_voice_avatar_reads(tmp_path):
    voices = [{"id": vid, "name": vid.split(":")[-1], "engine": vid.split(":")[0], "language": "it"} for vid in VOICES]
    info = {"voices": voices, "is_owner": True, "can_speak": True, "can_clone": True, "mp3": True, "clone_engines": []}
    speech = ("window.carlegid = { capabilities: () => Promise.resolve({ role: 'owner' }), publish: () => Promise.resolve({}),"
              " speech: { voices: () => Promise.resolve(" + json.dumps(info) + "), engines: () => Promise.resolve({engines: []}) } };")
    index = render(tmp_path / "voice", "voice", kinds.blank("voice", "Studio"), "Studio")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            found = _ratios(chrome, index, ".vs-avatar", "light", script=speech,
                            prepare=lambda page: page.locator(".vs-current").click())
            assert len(found) > len(VOICES) // 2 and min(found) >= 4.5, found
        finally:
            chrome.close()

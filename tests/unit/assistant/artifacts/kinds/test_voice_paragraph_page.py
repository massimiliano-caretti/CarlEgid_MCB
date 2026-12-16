"""
"Regenerate this paragraph" in the voice studio (assets/voice_paragraph.js), in headless Chrome with a real keyboard,
mouse and finger and a fake bridge that records what the page asks: the button shows when the newest audio has as many
paragraphs as the text and only the paragraph the cursor is in changed; it sends that paragraph alone with the
audio's id, its paragraphs and the index (with the audio's voice and settings), and the history gets the whole text.
No voice model runs (runtime/speech.py's splice is tested in tests/unit/api/routes/files/test_artifact_speech_routes.py).
"""

from __future__ import annotations

import json

import pytest

from engine.assistant.artifacts.kinds.voice import load
from tests.support.applice_browser import browser, render, watch_errors

playwright = pytest.importorskip("playwright.sync_api")

TEXT = "Il primo paragrafo.\n\nIl secondo paragrafo.\n\nIl terzo."
VOICES = [{"id": "kokoro:if_sara", "name": "Sara", "engine": "kokoro", "language": "it", "gender": "female"},
          {"id": "kokoro:im_nicola", "name": "Nicola", "engine": "kokoro", "language": "it", "gender": "male"}]
BRIDGE = """window.__speak = [];
window.carlegid = { capabilities: () => Promise.resolve({ role: 'owner' }), publish: () => Promise.resolve({}),
  speech: { voices: () => Promise.resolve(%s), engines: () => Promise.resolve({ engines: [] }),
    speak: (params) => { window.__speak.push(params); return Promise.resolve({ job_id: 'j1', status: 'done', done: 1,
      total: 1, position: 0, error: '', result: { asset_id: 'a2', format: 'wav', duration: 5.5, peaks: [0.2, 0.8],
      created: '2026-12-16T10:00:00Z', seconds: 0.4, paragraphs: [[0, 1], [1.6, 3.4], [4, 5.5]] } }); },
    job: () => Promise.resolve({}) } };""" % json.dumps({"voices": VOICES, "is_owner": True, "can_speak": True,
                                                        "can_clone": False, "mp3": False, "clone_engines": []})


def _source(text=TEXT, paragraphs=((0, 1), (1.6, 2.6), (3.2, 4.7))):
    entry = {"id": "g1", "text": TEXT, "voice": "kokoro:im_nicola", "asset_id": "a1", "duration": 4.7,
             "settings": {"speed": 1.2}, "paragraphs": [list(span) for span in paragraphs]}
    return {"voice.json": json.dumps({"text": text, "voice": "kokoro:if_sara", "history": [entry]})}


def _page(chrome, index, width=1280):
    page = chrome.new_page(locale="en-US", viewport={"width": width, "height": 820}, has_touch=width < 500)
    errors = watch_errors(page)
    page.add_init_script(BRIDGE)
    page.goto(index.as_uri())
    page.wait_for_function("() => window.CarlEgidVoiceStudio && window.CarlEgidVoiceStudio.canSpeak()")
    return page, errors


def _caret_in(page, words):
    page.locator(".vs-text").evaluate("(node, words) => { const at = node.value.indexOf(words) + words.length - 1;"
                                      " node.focus(); node.setSelectionRange(at, at); }", words)
    page.keyboard.press("ArrowRight")                                     # a real key: the cursor after the word


@pytest.mark.parametrize("width", [1280, 390])
def test_one_paragraph_is_said_again(tmp_path, width):
    index = render(tmp_path / "page", "voice", _source(), "Studio")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page, errors = _page(chrome, index, width)
            redo = page.locator(".vs-redo")
            _caret_in(page, "secondo")
            page.keyboard.type(" nuovo")                                  # the second paragraph edited
            assert redo.is_visible() and redo.get_attribute("data-paragraph") == "2"
            if width < 500:
                box = redo.bounding_box()
                page.touchscreen.tap(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
            else:
                redo.click()
            page.wait_for_function("() => window.__speak.length === 1")
            sent = page.evaluate("() => window.__speak[0]")
            assert sent["text"] == "Il secondo nuovo paragrafo." and sent["base"] == "a1" and sent["paragraph"] == 1
            assert sent["paragraphs"] == [[0, 1], [1.6, 2.6], [3.2, 4.7]]
            assert sent["voice"] == "kokoro:im_nicola" and sent["speed"] == 1.2          # the audio's own voice
            page.wait_for_function("() => document.querySelectorAll('.vs-history-list > li').length === 2")
            assert "Paragraph 2 said again" in page.locator(".vs-notice").inner_text()
            newest = page.evaluate("() => window.CarlEgidVoiceStudio.state.history[0]")
            assert newest["text"] == TEXT.replace("secondo", "secondo nuovo") and newest["asset_id"] == "a2"
            assert newest["paragraphs"] == [[0, 1], [1.6, 3.4], [4, 5.5]]
            assert page.evaluate("() => document.documentElement.scrollWidth") <= width
            assert errors == []
        finally:
            chrome.close()


def test_the_button_hides_when_more_than_one_paragraph_changed(tmp_path):
    index = render(tmp_path / "page", "voice", _source(), "Studio")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page, errors = _page(chrome, index)
            redo = page.locator(".vs-redo")
            _caret_in(page, "primo")
            page.keyboard.type("!")
            assert redo.is_visible()
            _caret_in(page, "terzo")
            page.keyboard.type("!")                                       # a second paragraph changed too
            assert not redo.is_visible()
            page.keyboard.press("Control+End")
            page.keyboard.press("Enter")
            page.keyboard.press("Enter")
            page.keyboard.type("Un quarto.")                              # a new paragraph: the whole text again
            assert not redo.is_visible()
            assert errors == []
        finally:
            chrome.close()


def test_the_paragraphs_are_kept_in_voice_json():
    kept = load(_source())["history"][0]["paragraphs"]
    assert kept == [[0, 1], [1.6, 2.6], [3.2, 4.7]]
    assert load(_source(paragraphs=((0, 2), (1, 3))))["history"][0]["paragraphs"] == []      # overlapping: dropped

"""
Pauses and "How to say it" in the voice studio (assets/voice_words.js), in headless Chrome with a real keyboard and
mouse and a fake bridge that records what the page asks: Short pause / Long pause write a marker where the cursor is,
"Regenerate this paragraph" sends the paragraph with its markers, the pronunciation list is edited in the page, saved
in voice.json (read back the same by kinds/voice.py) and sent with Generate; a lone marker is no paragraph. No voice
model runs (the engine's side: tests/unit/api/routes/files/test_artifact_speech_routes.py).
"""

from __future__ import annotations

import json

import pytest

from engine.assistant.artifacts.kinds.voice import clean_words, load
from tests.support.applice_browser import browser, render, watch_errors

playwright = pytest.importorskip("playwright.sync_api")

TEXT = "Il primo paragrafo.\n\nIl secondo paragrafo."
VOICES = [{"id": "kokoro:if_sara", "name": "Sara", "engine": "kokoro", "language": "it", "gender": "female"}]
BRIDGE = """window.__speak = []; window.__published = [];
window.carlegid = { capabilities: () => Promise.resolve({ role: 'owner' }),
  publish: (change) => { window.__published.push(change); return Promise.resolve({ version: 2 }); },
  speech: { voices: () => Promise.resolve(%s),
    speak: (params) => { window.__speak.push(params); return Promise.resolve({ job_id: 'j1', status: 'done', done: 1,
      total: 1, position: 0, error: '', result: { asset_id: 'a2', format: 'wav', duration: 5.5, peaks: [0.2, 0.8],
      created: '2026-12-16T10:00:00Z', seconds: 0.4, paragraphs: [[0, 1], [1.6, 3.4]] } }); },
    job: () => Promise.resolve({}) } };""" % json.dumps({"voices": VOICES, "is_owner": True, "can_speak": True,
                                                        "can_clone": False, "mp3": False, "clone_engines": []})


def _source():
    entry = {"id": "g1", "text": TEXT, "voice": "kokoro:if_sara", "asset_id": "a1", "duration": 4.0,
             "paragraphs": [[0, 1], [1.6, 2.6]]}
    return {"voice.json": json.dumps({"text": TEXT, "voice": "kokoro:if_sara", "history": [entry],
                                      "pronunciation": [{"word": "CNR", "say": "ci enne erre", "match_case": True}]})}


def test_pauses_and_the_pronunciation_list(tmp_path):
    index = render(tmp_path / "page", "voice", _source(), "Studio")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page = chrome.new_page(locale="en-US", viewport={"width": 1280, "height": 900})
            errors = watch_errors(page)
            page.add_init_script(BRIDGE)
            page.goto(index.as_uri())
            page.wait_for_function("() => window.CarlEgidVoiceStudio && window.CarlEgidVoiceStudio.canSpeak()")
            # a pause in the second paragraph: "Regenerate this paragraph" sends it with its marker
            text = page.locator(".vs-text")
            text.evaluate("(node) => { const at = node.value.indexOf('secondo') + 'secondo'.length; node.focus();"
                          " node.setSelectionRange(at, at); }")
            page.get_by_role("button", name="Long pause").click()
            assert text.input_value() == TEXT.replace("secondo", "secondo [pause 1.5s]")
            assert page.evaluate("() => document.activeElement.classList.contains('vs-text')")
            page.keyboard.type("x")                                           # the caret stays after the marker
            page.keyboard.press("Backspace")
            redo = page.locator(".vs-redo")
            assert redo.is_visible() and redo.get_attribute("data-paragraph") == "2"
            # a paragraph made only of a marker is no paragraph: the button still knows the second one
            page.keyboard.press("Control+End")
            page.keyboard.press("Enter")
            page.keyboard.press("Enter")
            page.get_by_role("button", name="Short pause").click()
            assert text.input_value().endswith("\n\n[pause 0.5s]")
            text.evaluate("(node) => { const at = node.value.indexOf('secondo'); node.focus(); node.setSelectionRange(at, at); }")
            page.keyboard.press("ArrowRight")
            assert redo.is_visible()
            redo.click()
            page.wait_for_function("() => window.__speak.length === 1")
            sent = page.evaluate("() => window.__speak[0]")
            assert sent["text"] == "Il secondo [pause 1.5s] paragrafo." and sent["paragraph"] == 1
            assert sent["pronunciation"] == [{"word": "CNR", "say": "ci enne erre", "whole_word": True,
                                              "match_case": True, "on": True}]
            # the list: one more row, typed; one switched off; Enter in "say it as" adds the next row
            words = page.locator(".vs-word")
            assert words.count() == 1 and words.first.locator(".vs-word-word").input_value() == "CNR"
            page.get_by_role("button", name="Add a pronunciation").click()
            assert page.evaluate("() => document.activeElement.getAttribute('data-w')") == "word1"
            page.keyboard.type("Reggio E.")
            page.keyboard.press("Tab")
            page.keyboard.type("Reggio Emilia")
            page.keyboard.press("Enter")
            assert words.count() == 3 and page.evaluate("() => document.activeElement.getAttribute('data-w')") == "word2"
            words.nth(1).get_by_label("Whole words only").uncheck()
            words.first.get_by_label("Used: off, the line is kept").uncheck()
            page.get_by_role("button", name="Remove this pronunciation").nth(2).click()      # the empty row
            assert words.count() == 2
            page.get_by_role("button", name="Generate", exact=True).click()
            page.wait_for_function("() => window.__speak.length === 2")
            sent = page.evaluate("() => window.__speak[1]")
            assert sent["pronunciation"] == [{"word": "Reggio E.", "say": "Reggio Emilia", "whole_word": False,
                                              "match_case": False, "on": True}]       # only the rows in use
            assert "[pause 1.5s]" in sent["text"] and "base" not in sent
            page.keyboard.press("Control+s")
            page.wait_for_function("() => window.__published.length > 0")
            saved = json.loads(page.evaluate("() => window.__published[window.__published.length - 1].files['voice.json']"))
            assert page.evaluate("() => document.documentElement.scrollWidth") <= 1280
            assert errors == []
        finally:
            chrome.close()
    assert saved["pronunciation"] == [
        {"word": "CNR", "say": "ci enne erre", "whole_word": True, "match_case": True, "on": False},
        {"word": "Reggio E.", "say": "Reggio Emilia", "whole_word": False, "match_case": False, "on": True}]
    assert load({"voice.json": json.dumps(saved)})["pronunciation"] == saved["pronunciation"]   # read back the same
    assert clean_words([{"word": "a", "say": "b", "regex": True}, {"word": "", "say": "x"}, "x"]) == []


def _bridge(role: str, can_speak: bool) -> str:
    info = {"voices": VOICES, "is_owner": role == "owner", "can_speak": can_speak, "can_clone": False, "mp3": False,
            "clone_engines": []}
    return BRIDGE.replace("role: 'owner'", f"role: '{role}'").replace(
        json.dumps({"voices": VOICES, "is_owner": True, "can_speak": True, "can_clone": False, "mp3": False,
                    "clone_engines": []}), json.dumps(info))


@pytest.mark.parametrize("role, can_speak, tools", [("owner", True, True), ("viewer", False, False),
                                                    ("viewer", True, True)])
def test_only_who_can_generate_gets_the_tools(tmp_path, role, can_speak, tools):
    """A listener (a shared link the owner did not open to generating) loads neither the pause buttons nor the
    pronunciation list's editor; the owner, and a viewer allowed to generate, get both, translated."""
    index = render(tmp_path / "page", "voice", _source(), "Studio")
    html = index.read_text(encoding="utf-8")
    assert "Add a pronunciation" not in html and "vs-pauses" not in html and "Short pause" not in html
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page = chrome.new_page(locale="it-IT", viewport={"width": 1280, "height": 900})
            errors = watch_errors(page)
            asked: list[str] = []
            page.on("request", lambda request: asked.append(request.url))
            page.add_init_script(_bridge(role, can_speak))
            page.goto(index.as_uri())
            page.wait_for_function("() => window.CarlEgidVoiceStudio && window.CarlEgidVoiceStudio.state.info")
            if tools:
                page.wait_for_selector(".vs-pause")
                assert page.locator(".vs-pause").all_inner_texts() == ["Pausa breve", "Pausa lunga"]
                assert page.locator(".vs-words h2").text_content() == "Come si dice"
                assert page.locator(".vs-word").count() == 1
            else:
                page.wait_for_timeout(300)
                assert page.locator(".vs-pauses, .vs-words").count() == 0
            assert any("voice-words." in url for url in asked) == tools
            assert page.locator(".vs-player").count() == 1 and page.locator(".vs-history").count() == 1
            assert errors == []
        finally:
            chrome.close()


def test_the_listener_page_is_back_to_its_size():
    """The page a listener receives carries no generator tools: about its size before they were added (193 927
    bytes for this studio on 2026-12-16, 218 986 with them)."""
    from engine.assistant.artifacts import kinds
    files = kinds.render("voice", _source(), "Studio")
    tools = [path for path in files if path.startswith("_vendor/carlegid-voice-words.")]
    assert len(tools) == 1 and b"Add a pronunciation" in files[tools[0]]
    assert len(files["index.html"]) < 200_000

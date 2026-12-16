"""
Small fixes of the AppliCE pages, checked in headless Chrome with real clicks and keys where the page is involved:
the voice studio's empty lists say what is true (no voices at all, none of your own yet, none matching), an animated
explanation never shows an empty step ("1 ·") and its step list fades where it is cut instead of a step sliding
under the heading, and a one-line React component is not refused for a default export it has.
"""

from __future__ import annotations

import json

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.examples import BY_NAME, source
from engine.assistant.artifacts.kinds import explainer, react
from tests.support.applice_browser import browser, render, watch_errors

playwright = pytest.importorskip("playwright.sync_api")


def _speech(voices: list[dict]) -> str:
    info = {"voices": voices, "is_owner": True, "can_speak": True, "can_clone": True, "mp3": True, "clone_engines": []}
    return ("window.carlegid = { capabilities: () => Promise.resolve({ role: 'owner' }), publish: () => Promise.resolve({}),"
            " speech: { voices: () => Promise.resolve(" + json.dumps(info) + "), engines: () => Promise.resolve({engines: []}) } };")


def test_the_voice_studio_says_what_its_empty_lists_mean(tmp_path):
    index = render(tmp_path / "page", "voice", kinds.blank("voice", "Studio"), "Studio")
    kokoro = {"id": "kokoro:if_x", "name": "Italian voice", "engine": "kokoro", "language": "it", "gender": "female"}
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            for voices, listed in (([], "No voices available yet."), ([kokoro], "No voice matches")):
                page = chrome.new_page(locale="en-US")
                page.add_init_script(_speech(voices))
                page.goto(index.as_uri())
                page.locator(".vs-current").click()
                if voices:
                    page.locator(".vs-search").click()
                    page.keyboard.type("zzz")
                assert page.locator(".vs-voices .vs-none").inner_text() == listed
                mine = page.evaluate("() => getComputedStyle(document.querySelector('.vs-mine'), '::after').content")
                assert "No voices of your own yet" in mine
                page.close()
        finally:
            chrome.close()


def test_an_explanation_never_shows_an_empty_step():
    blank = kinds.render("explainer", explainer.blank("Blank"), "Blank")["index.html"].decode()
    assert '<span class="ex-cap">·</span>' not in blank and "From the start to the end" in blank
    page = kinds.render("explainer", {explainer.ENTRY: "# T\n\nbox: Sun\nbox: Leaf\n\n1. Sun -> Leaf |\n2. Leaf |\n"},
                        "T")["index.html"].decode()
    assert '<span class="ex-cap">Sun → Leaf</span>' in page and '<span class="ex-cap">Leaf</span>' in page


def test_the_step_list_shows_the_current_step_and_fades_where_it_is_cut(tmp_path):
    example = BY_NAME["heat_pump_explainer"]
    index = render(tmp_path / "page", example.kind, source(example.name), example.title)
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            for height in (800, 560):
                page = chrome.new_page(viewport={"width": 1280, "height": height})
                errors = watch_errors(page)
                page.goto(index.as_uri())
                page.locator(".ex-next").click()
                page.keyboard.press("End")
                page.wait_for_timeout(200)
                state = page.evaluate("""() => {
                  const list = document.querySelector('.ex-list ol'), box = list.getBoundingClientRect();
                  const steps = [...list.querySelectorAll('.ex-step')].map((s) => s.getBoundingClientRect());
                  const last = steps[steps.length - 1];
                  return { cutTop: list.classList.contains('ex-cut-top'), firstShown: steps[0].top >= box.top - 1,
                           lastShown: last.top >= box.top - 1 && last.bottom <= box.bottom + 1 };
                }""")
                assert state["lastShown"] and (state["firstShown"] or state["cutTop"]), (height, state)
                if height == 800:
                    assert state["firstShown"]                    # every step fits beside the diagram on a desktop
                assert errors == []
                page.close()
        finally:
            chrome.close()


@pytest.mark.parametrize("code", [
    'import React from "react"; export default function App() { return <p>Hi</p>; }',
    'const App = () => <p>Hi</p>; export default App;',
    'function Card() { return <p>Hi</p>; }; export { Card as default };',
])
def test_a_one_line_component_has_its_default_export(code):
    assert not any("default export" in problem for problem in react.validate({"App.jsx": code}))


def test_every_import_of_a_one_line_component_is_seen():
    problems = react.validate({"App.jsx": 'import { Sun } from "lucide-react"; import x from "framer-motion"; '
                                          "export default function App() { return <Sun/>; }"})
    assert any("framer-motion" in problem for problem in problems)

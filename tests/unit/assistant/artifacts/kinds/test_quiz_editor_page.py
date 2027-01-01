"""
The quiz kind's in-page editor (assets/quiz_edit.js on assets/edit_core.js), driven in headless Chrome with real
mouse and keyboard events: a blank quiz opens ready to type, questions of every type are written, reordered, deleted
and undone, Save publishes quiz.md through the bridge, and the published source reads back and renders the same;
a reader (no owner / editor role) never loads the editor; a short answer is checked by the player.
"""

from __future__ import annotations

import json

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.examples import source
from engine.assistant.artifacts.kinds import quiz
from engine.assistant.artifacts.kinds.quiz_text import parse, to_markdown
from tests.support.applice_browser import BRIDGE, browser, render, watch_errors

playwright = pytest.importorskip("playwright.sync_api")

READER = BRIDGE.replace('role: "owner"', 'role: "viewer"')


def _published(page) -> dict:
    page.wait_for_function("() => window.__published.length > 0")
    return page.evaluate("() => window.__published[window.__published.length - 1]")


def test_a_blank_quiz_opens_ready_to_type_and_saves_every_question_type(tmp_path):
    index = render(tmp_path / "page", "quiz", kinds.blank("quiz", "Capitals"), "Capitals")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page = chrome.new_page(locale="en-US", viewport={"width": 1280, "height": 900})
            errors = watch_errors(page)
            page.add_init_script(BRIDGE)
            page.goto(index.as_uri())
            first = page.get_by_role("button", name="+ Add a question")
            first.wait_for()                                           # the empty state, editor open at once
            assert page.locator(".qz").is_hidden()
            first.click()
            page.keyboard.type("Capital of France?")
            page.locator('[data-k="i0-c0"]').click()
            page.keyboard.type("Paris")
            page.keyboard.press("Enter")                               # the next choice
            page.keyboard.type("Lyon")
            page.locator('[data-k="i0-r0"]').click()                    # the right answer
            page.get_by_role("button", name="+ Add a question").click()
            page.keyboard.type("Capital of Italy?")
            page.locator('[data-k="i1-type"]').select_option("short")
            page.locator('[data-k="i1-a0"]').click()
            page.keyboard.type("Rome")
            page.keyboard.press("Enter")
            page.keyboard.type("Roma")
            page.get_by_role("button", name="+ Add a question").click()
            page.keyboard.type("Berlin is in Germany.")
            page.locator('[data-k="i2-type"]').select_option("tf")
            page.get_by_role("button", name="+ Add a flashcard").click()
            page.keyboard.type("Spain")
            page.locator('[data-k="i3-back"]').click()
            page.keyboard.type("Madrid")
            # the live preview follows the step being written
            assert page.locator(".qe-side h2").inner_text() == "Spain"
            # reorder with the keyboard, then delete and undo
            page.locator('[data-k="i3-front"]').focus()
            page.keyboard.press("Alt+ArrowUp")
            assert page.locator('[data-k="i2-front"]').input_value() == "Spain"
            page.locator(".qe-card").nth(0).get_by_role("button", name="Delete").click()
            assert page.locator(".qe-card").count() == 3
            page.keyboard.press("Control+z")
            assert page.locator(".qe-card").count() == 4
            assert page.locator('[data-k="i0-text"]').input_value() == "Capital of France?"
            page.keyboard.press("Control+s")
            change = _published(page)
            page.get_by_role("button", name="Done").click()
            assert page.locator(".qz").is_visible() and page.locator(".ce-host").is_hidden()
            assert errors == []
        finally:
            chrome.close()
    files = change["files"]
    assert files["quiz.json"] is None and set(files) == {"quiz.md", "quiz.json"}
    data = parse(files["quiz.md"])
    assert data["title"] == "Capitals"
    assert [item["type"] for item in data["items"]] == ["question", "short", "card", "question"]
    assert data["items"][0] == {"type": "question", "text": "Capital of France?", "choices": ["Paris", "Lyon"],
                                "answer": [0], "explain": ""}
    assert data["items"][1]["accept"] == ["Rome", "Roma"]
    assert data["items"][2] == {"type": "card", "front": "Spain", "back": "Madrid"}
    assert data["items"][3]["choices"] == ["True", "False"]
    rendered = kinds.render("quiz", {"quiz.md": files["quiz.md"]}, "Capitals")
    html = rendered["index.html"].decode()
    assert "Capital of Italy?" in html and 'class="qz-step qz-q qz-short"' in html
    exported = kinds.export("quiz", "md", {"quiz.md": files["quiz.md"]}, "Capitals")
    assert exported.ok and parse(exported.content.decode()) == data


def test_editing_an_example_keeps_the_rest_and_a_reader_gets_no_editor(tmp_path):
    index = render(tmp_path / "page", "quiz", dict(source("planets_quiz")), "Planets")
    before = quiz.load(source("planets_quiz"))
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            reader = chrome.new_page(locale="en-US", viewport={"width": 390, "height": 800})
            reader.add_init_script(READER)
            loaded = []
            reader.on("request", lambda request: loaded.append(request.url))
            reader.goto(index.as_uri())
            reader.wait_for_timeout(400)
            assert reader.locator(".ce-bar").count() == 0
            assert not any("_build/" in url for url in loaded)
            page = chrome.new_page(locale="en-US", viewport={"width": 390, "height": 800}, has_touch=True)
            errors = watch_errors(page)
            page.add_init_script(BRIDGE)
            page.goto(index.as_uri())
            page.get_by_role("button", name="✎ Edit").tap()               # a phone: touch
            page.locator('[data-k="i0-c0"]').tap()
            page.keyboard.press("End")
            page.keyboard.type(", the ringed one")
            page.get_by_role("button", name="Save").tap()
            change = _published(page)
            assert errors == []
        finally:
            chrome.close()
    data = parse(change["files"]["quiz.md"])
    assert data["items"][0]["choices"][0] == "Saturn, the ringed one"
    assert data["items"][1:] == before["items"][1:] and data["title"] == before["title"]


def test_a_card_back_that_markdown_would_misread_is_saved_as_json(tmp_path):
    index = render(tmp_path / "page", "quiz", {"quiz.md": "# T\n\n## Front\nBack\n"}, "T")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page = chrome.new_page(locale="en-US")
            page.add_init_script(BRIDGE)
            page.goto(index.as_uri())
            page.get_by_role("button", name="✎ Edit").click()
            page.locator('[data-k="i0-back"]').fill("- [x] looks like a choice")
            page.keyboard.press("Control+s")
            change = _published(page)
        finally:
            chrome.close()
    assert change["files"]["quiz.md"] is None
    data = quiz.load({"quiz.json": change["files"]["quiz.json"]})
    assert data["items"] == [{"type": "card", "front": "Front", "back": "- [x] looks like a choice"}]


def test_the_player_checks_a_short_answer_without_case_or_accents(tmp_path):
    text = "# T\n\n## Capital of Italy?\n= Roma\n= Rome\n> The capital since 1871.\n"
    index = render(tmp_path / "page", "quiz", {"quiz.md": text}, "T")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page = chrome.new_page(locale="en-US")
            errors = watch_errors(page)
            page.goto(index.as_uri())
            box = page.locator(".qz-input")
            box.click()
            page.keyboard.type("  rÓme ")
            page.keyboard.press("Enter")
            assert page.locator(".qz-result").inner_text() == "✓ That's right"
            assert page.locator(".qz-explain").is_visible()
            assert errors == []
        finally:
            chrome.close()
    assert json.loads(kinds.export("quiz", "json", {"quiz.md": text}, "T").content)["items"][0]["accept"] == ["Roma", "Rome"]


def test_matching_ordering_shuffle_and_time_limits_are_authored_and_saved(tmp_path):
    index = render(tmp_path / "page", "quiz", kinds.blank("quiz", "Sky"), "Sky")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page = chrome.new_page(locale="en-US", viewport={"width": 1280, "height": 900})
            errors = watch_errors(page)
            page.add_init_script(BRIDGE)
            page.goto(index.as_uri())
            page.get_by_role("button", name="+ Add a question").click()
            page.keyboard.type("Match the moons")
            page.locator('[data-k="i0-type"]').select_option("match")
            page.locator('[data-k="i0-p0"]').click()
            page.keyboard.type("Earth")
            page.locator('[data-k="i0-p0r"]').click()
            page.keyboard.type("Moon")
            page.locator('[data-k="i0-p1"]').click()
            page.keyboard.type("Mars")
            page.locator('[data-k="i0-p1r"]').click()
            page.keyboard.type("Phobos")
            assert "Not saved until it is complete" not in page.locator(".qe-card").nth(0).inner_text()   # 2 pairs
            assert page.locator(".qe-side .qz-pair").count() == 2                 # the preview: the right pairs
            page.get_by_role("button", name="+ Add a question").click()
            page.keyboard.type("From the Sun")
            page.locator('[data-k="i1-type"]').select_option("order")
            for n, name in enumerate(("Venus", "Mercury", "Earth")):
                page.locator(f'[data-k="i1-o{n}"]').click()
                page.keyboard.type(name)
            page.locator('[data-k="i1-o1"]').focus()
            page.keyboard.press("Alt+ArrowUp")                                    # Mercury first
            assert page.locator('[data-k="i1-o0"]').input_value() == "Mercury"
            page.locator('[data-k="i1-time"]').fill("45")
            page.locator('[data-k="shuffle"]').select_option("both")
            page.locator('[data-k="time"]').fill("2.5")
            page.locator('[data-k="each"]').fill("30")
            page.keyboard.press("Control+s")
            change = _published(page)
            assert errors == []
        finally:
            chrome.close()
    data = parse(change["files"]["quiz.md"])
    assert (data["shuffle"], data["time"], data["each"]) == ("both", 150, 30)
    assert data["items"] == [
        {"type": "match", "text": "Match the moons", "pairs": [["Earth", "Moon"], ["Mars", "Phobos"]], "explain": ""},
        {"type": "order", "text": "From the Sun", "order": ["Mercury", "Venus", "Earth"], "explain": "", "time": 45}]
    assert to_markdown(data) == change["files"]["quiz.md"]                       # the two writers agree


SAMPLES = [
    {"title": "T", "summary": "S", "items": [], "shuffle": "questions"},
    {"title": "", "summary": "", "items": [{"type": "match", "text": "Q", "pairs": [["a b", "c"], ["d", "e → f"]],
                                            "explain": "why", "time": 3600}], "time": 90, "each": 600},
    {"title": "Orders", "summary": "", "items": [
        {"type": "order", "text": "Steps?", "order": ["1st", "second [ok]", "third"], "explain": ""},
        {"type": "question", "text": "Pick", "choices": ["x", "y"], "answer": [1], "explain": "", "time": 61},
        {"type": "short", "text": "Say", "accept": ["hi"], "explain": "", "time": 5},
        {"type": "card", "front": "F", "back": "time: 5s"}]},
    {"title": "Unsafe", "summary": "", "items": [{"type": "match", "text": "Q", "pairs": [["a -> b", "c"], ["d", "e"]],
                                                  "explain": ""}]},
    {"title": "Unsafe too", "summary": "time: 5m", "items": []},
    {"title": "Unsafe order", "summary": "", "items": [{"type": "order", "text": "Q", "order": ["[x] a", "b"],
                                                        "explain": ""}]},
]


def test_the_page_writes_quiz_md_as_the_kind_does(tmp_path):
    index = render(tmp_path / "page", "quiz", {"quiz.md": "# T\n\n## A\nB\n"}, "T")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page = chrome.new_page()
            page.add_init_script(BRIDGE)
            page.goto(index.as_uri())
            page.wait_for_function("() => window.CarlEgidQuizText")
            written = page.evaluate("(all) => all.map((d) => [window.CarlEgidQuizText.markdown(d), "
                                    "window.CarlEgidQuizText.safe(d)])", SAMPLES)
        finally:
            chrome.close()
    for data, (text, safe) in zip(SAMPLES, written):
        assert text == to_markdown(data)
        assert safe == (parse(text) == data), data["title"]                    # safe: it reads back the same
    assert [safe for _, safe in written] == [True, True, True, False, False, False]

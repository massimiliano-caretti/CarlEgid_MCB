"""
The code kind's in-page editor (assets/code_edit.js on assets/edit_core.js, CodeMirror 6 from the vendored bundle the
notebook ships), driven in headless Chrome with real mouse and keyboard events: a blank snippet opens ready to type,
the language names the file (the old one is removed at the save), undo / redo, search and line wrapping work, Save
publishes the file and the page renders it; a line's number links to it (#L3) in the read view.
"""

from __future__ import annotations

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.examples import source
from engine.assistant.artifacts.kinds import vendored
from tests.support.applice_browser import BRIDGE, browser, render, watch_errors

playwright = pytest.importorskip("playwright.sync_api")


def test_a_blank_snippet_is_written_named_by_its_language_and_saved(tmp_path):
    files = kinds.blank("code", "Hello")
    rendered = kinds.render("code", files, "Hello")
    assert vendored.path_of("codemirror") in rendered                         # the editor's bundle rides in the version
    page_html = rendered["index.html"].decode()                               # ...and is not in the page (named only)
    assert f'data-editor="{vendored.path_of("codemirror")}"' in page_html and "CodeMirror6" not in page_html
    index = render(tmp_path / "page", "code", files, "Hello")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page = chrome.new_page(locale="en-US", viewport={"width": 1280, "height": 800})
            errors = watch_errors(page)
            page.add_init_script(BRIDGE)
            page.goto(index.as_uri())
            editor = page.locator(".co-editor .cm-content")
            editor.wait_for()                                     # empty: the editor is open at once
            assert page.evaluate("() => document.activeElement.classList.contains('cm-content')")
            page.locator('[data-k="lang"]').select_option("py")
            editor.click()
            page.keyboard.type("def greet(name):\nreturn 'hi ' + name\n")
            page.keyboard.press("Shift+Tab")
            page.keyboard.type("print(greet('you'))")
            page.keyboard.press("Control+z")
            assert "print" not in editor.inner_text()
            page.keyboard.press("Control+y")
            assert "print(greet('you'))" in editor.inner_text()
            assert page.locator(".co-file code").inner_text() == "snippet.py"
            assert page.locator(".co-editor .tok-keyword").first.inner_text() == "def"    # Python's grammar
            assert page.locator(".co-editor .cm-line").nth(2).get_attribute("data-n") == "3"
            page.get_by_role("button", name="↩ Wrap lines").click()
            assert page.locator(".co-editor .cm-lineWrapping").count() == 1
            page.get_by_role("button", name="⌕ Search").click()
            page.locator(".cm-search input[name=search]").wait_for()
            page.keyboard.press("Escape")
            editor.click()
            page.keyboard.press("Control+s")
            page.wait_for_function("() => window.__published.length === 1")
            page.locator('[data-k="lang"]').select_option("rs")
            page.get_by_role("button", name="Save").click()
            page.wait_for_function("() => window.__published.length === 2")
            first, second = page.evaluate("() => window.__published")
            assert errors == []
        finally:
            chrome.close()
    code = "def greet(name):\n    return 'hi ' + name\nprint(greet('you'))"
    assert first["files"] == {"snippet.py": code, "snippet.txt": None}
    assert second["files"] == {"snippet.rs": code, "snippet.py": None}
    page_html = kinds.render("code", {"snippet.py": code}, "Hello")["index.html"].decode()
    assert "greet" in page_html and "snippet.py" in page_html
    assert kinds.export("code", "source", {"snippet.py": code}, "Hello").content.decode() == code


def test_a_line_number_links_to_its_line_and_a_reader_gets_no_editor(tmp_path):
    index = render(tmp_path / "page", "code", dict(source("debounce")), "Debounce")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page = chrome.new_page(locale="en-US")
            errors = watch_errors(page)
            loaded = []
            page.on("request", lambda request: loaded.append(request.url))
            page.add_init_script(BRIDGE.replace('role: "owner"', 'role: "viewer"'))
            page.goto(index.as_uri() + "#L5")
            assert page.locator("pre.lines .line.hl").count() == 1
            third = page.locator("pre.lines .line").nth(2)
            box = third.bounding_box()
            page.mouse.click(box["x"] + 10, box["y"] + box["height"] / 2)          # on the line's number
            assert page.evaluate("() => location.hash") == "#L3"
            page.locator("pre.lines .line").nth(4).click(position={"x": 10, "y": 5}, modifiers=["Shift"])
            assert page.evaluate("() => location.hash") == "#L3-L5" and page.locator(".line.hl").count() == 3
            page.wait_for_timeout(300)
            assert page.locator(".ce-bar").count() == 0                         # the kind code only, no editor
            assert not any("_build/" in url or "-edit." in url or "codemirror" in url for url in loaded), loaded
            assert errors == []
        finally:
            chrome.close()

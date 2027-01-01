"""
The mermaid kind's source editor, as Mermaid Live has it (assets/mermaid_edit.js on edit_core.js, CodeMirror 6 from
the bundle the code kind ships), driven in headless Chrome with a real keyboard: "Edit source" opens diagram.mmd
beside the drawing, which is drawn again as the text is typed (debounced) with the readable first view kept; code
Mermaid cannot read keeps the last good drawing (dimmed) and says what is wrong in plain words, its line marked; Done
and the autosave wait for a diagram that draws; Save publishes diagram.mmd. A reader's page loads none of it.
"""

from __future__ import annotations

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.kinds import vendored
from tests.support.applice_browser import BRIDGE, browser, render, serve_folder, watch_errors

playwright = pytest.importorskip("playwright.sync_api")

CODE = "flowchart TD\n  A[Plan the trip] --> B{Passport valid?}\n  B -->|yes| C[Book the flights]"
READER = BRIDGE.replace('role: "owner"', 'role: "viewer"')


def _labels(page) -> str:
    return page.locator("#diagram svg").text_content()


def _type_at_end(page, text):
    page.locator(".mm-editor .cm-content").click()
    page.keyboard.press("Control+End")
    page.keyboard.type(text)


def _in_view(page) -> bool:
    return page.evaluate("""() => { const s = document.getElementById('diagram').getBoundingClientRect();
      const c = document.querySelector('.diagram-canvas').getBoundingClientRect();
      return c.width > 50 && c.left >= s.left - 1 && c.top >= s.top - 1 && c.left < s.right && c.top < s.bottom; }""")


def test_the_source_is_edited_beside_a_live_drawing(tmp_path):
    rendered = kinds.render("mermaid", {"diagram.mmd": CODE}, "Trip")
    assert vendored.path_of("codemirror") in rendered                         # the editor's bundle rides in the version
    page_html = rendered["index.html"].decode()
    assert "codemirror" not in page_html and "mm-problem" not in page_html    # ...and none of it is in the page
    assert "ce-edit" not in kinds.export("mermaid", "html", {"diagram.mmd": CODE}, "Trip").content.decode()[:20000]
    index = render(tmp_path / "page", "mermaid", {"diagram.mmd": CODE}, "Trip")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page = chrome.new_page(locale="en-US", viewport={"width": 1400, "height": 860})
            errors = watch_errors(page)
            page.add_init_script(BRIDGE)
            page.clock.install()
            page.goto(index.as_uri())
            opener = page.get_by_role("button", name="✎ Edit source")
            opener.wait_for()
            tools = page.locator(".diagram-tools").bounding_box()
            spot = opener.bounding_box()
            assert spot["x"] + spot["width"] < tools["x"]                     # not under the zoom buttons
            page.wait_for_function("() => document.querySelector('#diagram svg')")
            opener.click()
            page.locator(".mm-editor .cm-content").wait_for()
            source_box = page.locator(".ce-host").bounding_box()
            assert source_box["x"] + source_box["width"] <= page.locator("#diagram").bounding_box()["x"] + 1   # beside

            _type_at_end(page, "\nC --> D[Pack the bags]")          # the indent kept by Enter
            page.wait_for_function("() => document.querySelector('#diagram svg').textContent.includes('Pack the bags')")
            assert page.locator(".mm-chip").inner_text() == "✓ Drawn" and _in_view(page)

            _type_at_end(page, "\nD -->")                                      # unfinished: the last drawing stays
            problem = page.locator(".mm-problem strong")
            problem.wait_for(timeout=3000)
            assert problem.inner_text() == "Line 5 stops before it is complete"
            assert "Pack the bags" in _labels(page)
            assert page.locator("#diagram.mm-stale").count() == 1
            assert page.locator(".mm-bad-line").get_attribute("data-n") == "5"
            assert "Expecting" in page.locator(".mm-problem pre").text_content()
            page.get_by_role("button", name="Done").click()                    # Done waits for a diagram that draws
            assert page.locator(".ce-host").is_visible()
            page.clock.run_for(25000)                                          # and so does the autosave
            assert page.evaluate("() => window.__published.length") == 0

            page.keyboard.type(" E[Leave]")
            page.wait_for_function("() => document.querySelector('#diagram svg').textContent.includes('Leave')")
            assert page.locator(".mm-problem").is_hidden() and page.locator("#diagram.mm-stale").count() == 0
            assert _in_view(page)

            page.keyboard.press("Control+a")
            page.keyboard.type("hello there")
            page.locator(".mm-problem strong").wait_for(timeout=3000)
            assert page.locator(".mm-problem strong").inner_text().startswith("The first line should name the kind")
            page.keyboard.press("Control+z")                                   # CodeMirror's own undo
            page.wait_for_function("() => !document.querySelector('.mm-problem').textContent")
            page.keyboard.press("Control+s")
            page.wait_for_function("() => window.__published.length === 1")
            saved = page.evaluate("() => window.__published[0].files")
            assert saved == {"diagram.mmd": CODE + "\n  C --> D[Pack the bags]\n  D --> E[Leave]"}
            assert page.locator("body > [id^=dcarlegid]").count() == 0          # no drawing left behind by an error
            assert errors == []
        finally:
            chrome.close()


def test_a_reader_gets_no_editor(tmp_path):
    index = render(tmp_path / "page", "mermaid", {"diagram.mmd": CODE}, "Trip")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page = chrome.new_page(locale="en-US")
            asked = []
            page.on("request", lambda request: asked.append(request.url))
            page.add_init_script(READER)
            page.goto(index.as_uri())
            page.wait_for_function("() => document.querySelector('#diagram svg')")
            page.wait_for_timeout(300)
            assert page.locator(".ce-edit-btn").count() == 0
            assert not [url for url in asked if "_build/" in url or "codemirror" in url], asked
        finally:
            chrome.close()


def test_the_button_does_not_wait_for_the_editor_bundle(tmp_path):
    """Edit source is there as soon as the editor's own small file is: CodeMirror (444 KB) comes beside it, and a press
    before it has come opens the panel at once and puts the editor in it when it does."""
    index = render(tmp_path / "page", "mermaid", {"diagram.mmd": CODE}, "Trip")
    bundle = index.parent / vendored.path_of("codemirror")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            context = chrome.new_context(locale="en-US", viewport={"width": 1400, "height": 860})
            serve_folder(context, index.parent)
            held = []
            context.route("**/_vendor/codemirror*", lambda route: held.append(route))   # still on its way
            page = context.new_page()
            errors = watch_errors(page)
            page.add_init_script(BRIDGE)
            page.goto("http://art.test/index.html")
            opener = page.get_by_role("button", name="✎ Edit source")
            opener.wait_for(timeout=5000)
            page.wait_for_function("() => document.querySelector('#diagram svg')")
            assert held and page.locator(".cm-content").count() == 0
            opener.click()
            assert page.locator(".mm-bar").is_visible() and page.locator(".cm-content").count() == 0
            held[0].fulfill(status=200, body=bundle.read_bytes(), content_type="text/javascript")
            page.locator(".mm-editor .cm-content").wait_for()
            assert page.evaluate("() => document.activeElement.classList.contains('cm-content')")
            _type_at_end(page, "\nC --> D[Pack the bags]")
            page.wait_for_function("() => document.querySelector('#diagram svg').textContent.includes('Pack the bags')")
            assert not errors, errors
        finally:
            chrome.close()

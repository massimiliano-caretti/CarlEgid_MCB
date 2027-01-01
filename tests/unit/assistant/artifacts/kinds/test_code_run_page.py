"""
The code kind's Run and Preview (kinds/code.py, assets/code_run.js), driven in headless Chrome with real clicks and
keys, the page served with the AppliCE's own Content-Security-Policy (serving.py):
  - nothing runs before a press: no preview frame, no run, not even the Run / Preview code is loaded;
  - the preview of an HTML snippet is a srcdoc frame with sandbox="allow-scripts" only: its script reaches nothing of
    the page (no same-origin) and makes no request (fetch, a picture, a navigation away: the CSP), in both the owner's
    real-origin page and the opaque one; Markdown and CSS previews run no script at all;
  - Run sends the snippet to the runtime bridge (carlegid.run) and writes its output under the code (text, never
    markup); Stop; without the bridge, or without the local Pyodide, it says so and runs nothing;
  - other languages get an honest note and no button; the editor's preview follows the typing, beside the editor on
    a wide screen and below it on a phone.
"""

from __future__ import annotations

import json

import pytest

from engine.assistant.artifacts import kinds, serving
from tests.support.applice_browser import BRIDGE, browser, render, watch_errors

playwright = pytest.importorskip("playwright.sync_api")

HOST = "http://art.test/a/art1/"
# a snippet that tries every way out: the page, the network, a navigation
ESCAPE = """<!doctype html><html><head><title>t</title></head><body><h1 id="hello">Hello preview</h1>
<script>
var found = [];
try { found.push("parent:" + parent.document.title); } catch (e) { found.push("parent blocked"); }
try { found.push("secret:" + parent.secret); } catch (e) { found.push("secret blocked"); }
try { found.push("storage:" + typeof localStorage.length); } catch (e) { found.push("storage blocked"); }
var picture = new Image(); picture.src = "http://evil.test/picture.png";
fetch("http://evil.test/data").then(function () { found.push("fetched"); }, function () { found.push("fetch blocked"); })
  .then(function () { return fetch("http://art.test/a/art1/snippet.html"); })
  .then(function () { found.push("own fetched"); }, function () { found.push("own fetch blocked"); })
  .then(function () { document.body.setAttribute("data-found", JSON.stringify(found)); });
document.getElementById("hello").onclick = function () { document.title = "leaving"; location.href = "http://evil.test/away"; };
</script></body></html>"""
# the fake bridge's Run: records the starts, answers with the events the interface would send
RUN = """window.__runs = []; window.__stops = 0; window.__runState = window.__runState || { on: true, python: true };
window.carlegid.run = { state: function () { return Promise.resolve(window.__runState); },
  start: function (language, code, run) { window.__runs.push([language, code]);
    var send = function (payload, ms) { setTimeout(function () { payload.run = run; window.__runListener(payload); }, ms); };
    if (code.indexOf("forever") < 0) { send({ type: "stdout", text: "hi <b>there</b>\\n" }, 20);
      send({ type: "result", text: "42" }, 30); send({ type: "done", ms: 1234 }, 40); }
    else { window.__pendingStop = function () { send({ type: "stopped" }, 5); }; }
    return Promise.resolve({ run: run }); },
  stop: function () { window.__stops += 1; if (window.__pendingStop) window.__pendingStop(); return Promise.resolve({ stopped: true }); },
  on: function (listener) { window.__runListener = listener; } };"""


def _serve(context, folder, sandboxed: bool):
    """The rendered files at HOST with the AppliCE's own policy; every request recorded."""
    policy = serving.content_security_policy("http://art.test", "art1", "art.test", False, sandboxed=sandboxed,
                                             ancestor="http://host.test")
    seen: list[str] = []

    def handle(route):
        url = route.request.url
        seen.append(url)
        if not url.startswith(HOST):
            route.fulfill(status=200, body="caught", content_type="text/plain")
            return
        relative = url[len(HOST):].split("#")[0].split("?")[0] or "index.html"
        target = folder / relative
        if not target.is_file():
            route.fulfill(status=404, body="")
            return
        kind = "text/html" if relative.endswith(".html") else "text/javascript" if relative.endswith(".js") else "text/plain"
        route.fulfill(status=200, body=target.read_bytes(), content_type=kind,
                      headers={"Content-Security-Policy": policy})
    context.route("http://**/*", handle)
    return seen


@pytest.mark.parametrize("sandboxed", [False, True])
def test_the_preview_reaches_neither_the_page_nor_the_network_and_waits_for_a_press(tmp_path, sandboxed):
    render(tmp_path / "page", "code", {"snippet.html": ESCAPE}, "Escape")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            context = chrome.new_context(locale="en-US", viewport={"width": 1280, "height": 800})
            seen = _serve(context, tmp_path / "page", sandboxed)
            page = context.new_page()
            errors = watch_errors(page)
            page.goto(HOST)
            page.evaluate("() => { window.secret = 'kept'; }")
            page.wait_for_timeout(400)
            assert page.locator("iframe").count() == 0                              # nothing before a press
            assert not any("code-run." in url or "marked" in url for url in seen)    # ...not even its code
            assert page.locator("[data-action=run]").count() == 0
            tool = page.get_by_role("button", name="Preview", exact=True)
            assert tool.get_attribute("aria-pressed") == "false"
            tool.click()
            frame = page.locator("iframe.cr-frame")
            frame.wait_for()
            assert frame.get_attribute("sandbox") == "allow-scripts"               # never allow-same-origin
            inner = page.frame_locator("iframe.cr-frame")
            inner.locator("body[data-found]").wait_for()
            found = json.loads(inner.locator("body").get_attribute("data-found"))
            # the navigation away, tried once the report is read (it takes the report away with the document)
            assert inner.locator("#hello").evaluate("h => { h.click(); return document.title; }") == "leaving"
            page.wait_for_timeout(1000)
            assert tool.get_attribute("aria-pressed") == "true"
            assert page.locator("main.code").evaluate("m => m.classList.contains('cr-split')")
            code_box, preview_box = page.locator("pre.lines").bounding_box(), page.locator(".cr-preview").bounding_box()
            assert preview_box["x"] > code_box["x"] + code_box["width"] - 1          # beside the code
            assert errors == []
        finally:
            chrome.close()
    assert found[:3] == ["parent blocked", "secret blocked", "storage blocked"]
    assert "fetch blocked" in found and "own fetch blocked" in found and "fetched" not in found
    assert not any("evil.test" in url for url in seen)                            # no picture, no fetch, no navigation
    assert not any(url.endswith("snippet.html") for url in seen)


def test_markdown_css_and_svg_previews(tmp_path):
    cases = {"md": ("snippet.md", "# Title\n\nSome *text* <script>document.title='ran'</script>", ""),
             "css": ("snippet.css", "h1 { color: rgb(200, 0, 0); }", ""),
             "svg": ("snippet.svg", '<svg xmlns="http://www.w3.org/2000/svg" width="40" height="40"><circle id="c" '
                                    'cx="20" cy="20" r="10"/></svg>', "allow-scripts")}
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            for name, (path, code, sandbox) in cases.items():
                index = render(tmp_path / name, "code", {path: code}, name)
                page = chrome.new_page(locale="en-US", viewport={"width": 390, "height": 800})
                errors = watch_errors(page)
                page.goto(index.as_uri())
                page.get_by_role("button", name="Preview", exact=True).click()
                frame = page.locator("iframe.cr-frame")
                frame.wait_for()
                assert frame.get_attribute("sandbox") == sandbox, name
                inner = page.frame_locator("iframe.cr-frame")
                if name == "md":
                    assert inner.locator("h1").inner_text() == "Title" and inner.locator("em").inner_text() == "text"
                    assert inner.locator("title").count() == 0 or "ran" not in page.frames[1].title()
                elif name == "css":
                    assert inner.locator("h1").evaluate("h => getComputedStyle(h).color") == "rgb(200, 0, 0)"
                else:
                    inner.locator("#c").wait_for(state="attached")
                code_box, preview_box = page.locator("pre.lines").bounding_box(), page.locator(".cr-preview").bounding_box()
                assert preview_box["y"] >= code_box["y"] + code_box["height"] - 1, name   # below the code on a phone
                page.get_by_role("button", name="Hide the preview").click()
                assert page.locator("iframe").count() == 0
                assert errors == []
                page.close()
        finally:
            chrome.close()


def test_run_asks_the_bridge_after_a_press_and_writes_the_output_as_text(tmp_path):
    index = render(tmp_path / "page", "code", {"snippet.py": "print('hi')\n6 * 7"}, "Hello")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page = chrome.new_page(locale="en-US")
            errors = watch_errors(page)
            page.add_init_script(BRIDGE.replace('role: "owner"', 'role: "viewer"') + RUN)
            page.goto(index.as_uri())
            page.wait_for_timeout(300)
            assert page.evaluate("() => window.__runs") == [] and page.locator(".cr-run").count() == 0
            run = page.get_by_role("button", name="Run")
            assert run.get_attribute("aria-disabled") is None
            run.click()
            page.locator(".cr-status[data-tone=ok]").wait_for()
            out = page.locator(".cr-out")
            assert page.evaluate("() => window.__runs") == [["python", "print('hi')\n6 * 7"]]
            assert out.locator("pre.cr-stdout").inner_text() == "hi <b>there</b>\n"     # text, never markup
            assert out.locator("b").count() == 0 and out.locator("pre.cr-result").inner_text() == "42"
            assert page.locator(".cr-status").inner_text() == "Finished in 1.2 s"
            assert page.locator(".cr-bar button", has_text="Stop").is_hidden()
            page.get_by_role("button", name="Close the output").click()
            assert page.locator(".cr-run").count() == 0
            assert errors == []
        finally:
            chrome.close()


def test_stop_and_an_honest_note_without_python_or_without_the_bridge(tmp_path):
    js = render(tmp_path / "js", "code", {"snippet.js": "// forever\nwhile (true) {}"}, "Loop")
    py = render(tmp_path / "py", "code", {"snippet.py": "print(1)"}, "One")
    rust = render(tmp_path / "rs", "code", {"snippet.rs": "fn main() {}"}, "Rust")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page = chrome.new_page(locale="en-US")
            errors = watch_errors(page)
            page.add_init_script(BRIDGE + RUN)
            page.goto(js.as_uri())
            page.get_by_role("button", name="Run").click()
            stop = page.locator(".cr-bar button", has_text="Stop")
            stop.wait_for()
            assert page.locator(".cr-panel.cr-running").count() == 1
            stop.click()
            page.locator(".cr-status[data-tone=warn]").wait_for()
            assert page.locator(".cr-status").inner_text() == "Stopped" and page.evaluate("() => window.__stops") == 1
            # without the local Pyodide: Run stays off and says why when pressed
            page.add_init_script("window.__runState = { on: true, python: false };")
            page.goto(py.as_uri())
            run = page.get_by_role("button", name="Run")
            page.wait_for_function("() => document.querySelector('[data-action=run]').getAttribute('aria-disabled') === 'true'")
            assert run.get_attribute("title") == "Python is not installed here yet"
            run.click(force=True)                                                   # aria-disabled: still pressable
            page.locator(".cr-run").wait_for()
            assert "local copy of Pyodide" in page.locator(".cr-out").inner_text()
            assert page.evaluate("() => window.__runs") == []
            # Run switched off on this CarlEgid: no button
            page.add_init_script("window.__runState = { on: false, python: true };")
            page.goto(py.as_uri())
            page.wait_for_function("() => document.querySelector('[data-action=run]').hidden")
            # the page opened alone (no bridge): said, nothing run
            alone = chrome.new_page(locale="en-US")
            alone.goto(py.as_uri())
            alone.get_by_role("button", name="Run").click()
            alone.locator(".cr-status[data-tone=warn]").wait_for()
            assert alone.locator(".cr-status").inner_text() == "Run works when this AppliCE is opened in CarlEgid"
            # another language: a note, no button
            alone.goto(rust.as_uri())
            assert alone.locator("[data-action=run], [data-action=preview]").count() == 0
            assert alone.locator(".code-head .note").inner_text() == "Only Python and JavaScript run in the page"
            assert errors == []
        finally:
            chrome.close()


def test_the_editors_preview_follows_the_typing_beside_then_below(tmp_path):
    index = render(tmp_path / "page", "code", {"snippet.html": "<h1>One</h1>"}, "Live")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page = chrome.new_page(locale="en-US", viewport={"width": 1280, "height": 800})
            errors = watch_errors(page)
            page.add_init_script(BRIDGE)
            page.goto(index.as_uri())
            page.get_by_role("button", name="✎ Edit").click()
            editor = page.locator(".co-editor .cm-content")
            editor.wait_for()
            page.get_by_role("button", name="◧ Preview").click()
            inner = page.frame_locator(".co-work iframe.cr-frame")
            assert inner.locator("h1").inner_text() == "One"
            editor.click()
            page.keyboard.press("Control+End")
            page.keyboard.type("<p id=\"two\">Two</p>")
            inner.locator("#two").wait_for()                                        # after the debounce
            editor_box, preview_box = page.locator(".co-editor").bounding_box(), page.locator(".co-work .cr-preview").bounding_box()
            assert preview_box["x"] > editor_box["x"] + editor_box["width"] - 1     # beside the editor
            page.set_viewport_size({"width": 390, "height": 800})
            editor_box, preview_box = page.locator(".co-editor").bounding_box(), page.locator(".co-work .cr-preview").bounding_box()
            assert preview_box["y"] >= editor_box["y"] + editor_box["height"] - 1   # below it on a phone
            page.locator('[data-k="lang"]').select_option("py")                     # not a page: the preview goes
            assert page.locator(".co-work iframe").count() == 0
            assert page.get_by_role("button", name="◧ Preview").is_hidden()
            assert page.get_by_role("button", name="▶ Run").is_visible()
            assert errors == []
        finally:
            chrome.close()


def test_the_page_carries_only_the_buttons_and_the_export_carries_the_code():
    rendered = kinds.render("code", {"snippet.py": "print(1)"}, "One")
    page = rendered["index.html"].decode()
    run_file = next(name for name in rendered if name.startswith("_vendor/carlegid-code-run."))
    assert f'data-run="{run_file}"' in page and "function documentOf" not in page
    assert "function documentOf" in rendered[run_file].decode() and "CarlEgidDemandTexts" in rendered[run_file].decode()
    assert "In a sandbox, without network" not in page                            # its labels ride in its file
    exported = kinds.export("code", "html", {"snippet.md": "# Hi"}, "Hi").content.decode()
    assert "function documentOf" in exported and 'data-run="' not in exported and "marked" in exported
    plain = kinds.export("code", "html", {"snippet.txt": "text"}, "Text").content.decode()
    assert "function documentOf" not in plain

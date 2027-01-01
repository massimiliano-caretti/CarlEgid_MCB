"""
The quiz page (engine/assistant/artifacts/kinds/assets/quiz.js, docs/ARTIFACTS.md §5 quiz) in headless Chromium,
rendered by the kind, with a stand-in for the runtime storage whose writes land late and out of order as two HTTP
requests may (skipped without a browser): answered with the keyboard to the end, the progress kept is the finished
one (live check 2026-12-13: the last card's save and the results' save raced and a finished quiz reopened on its last
card), and a page opened again with it shows the results without taking the focus.
"""

from __future__ import annotations

import threading
from functools import partial
from http.server import ThreadingHTTPServer

import pytest

from engine.assistant.artifacts import kinds
from tests.interface.test_composer_plus import _browser, _Quiet

playwright = pytest.importorskip("playwright.sync_api")

QUIZ = "# Keys\n\n## What is 2 + 2?\n\n- [ ] 3\n- [x] 4\n\n## Photosynthesis\n\nPlants make sugar from light.\n"

# window.carlegid.storage as the page sees it: each write lands after a delay, the second one late (out of order)
STORE = r"""
window.__writes = [];
window.__stored = JSON.parse(sessionStorage.getItem("quiz-store") || "null");
let delays = [30, 600, 30, 30, 30, 30];      // the card's grade lands after the results' save would
window.carlegid = { storage: {
  get: async () => ({ found: Boolean(window.__stored), value: window.__stored }),
  set: (key, value) => new Promise((resolve) => {
    const copy = JSON.parse(JSON.stringify(value));
    setTimeout(() => { window.__stored = copy; window.__writes.push(copy.done); sessionStorage.setItem("quiz-store", JSON.stringify(copy)); resolve({ ok: true }); }, delays.shift() ?? 30);
  }),
} };
"""


def test_the_finished_quiz_is_the_progress_kept(tmp_path):
    files = kinds.render("quiz", {"quiz.md": QUIZ}, title="Keys")
    for path, data in files.items():
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Quiet, directory=str(tmp_path)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with playwright.sync_playwright() as p:
            browser = _browser(p)
            context = browser.new_context()
            context.add_init_script(STORE)
            page = context.new_page()
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            url = f"http://127.0.0.1:{server.server_address[1]}/index.html"
            page.goto(url, wait_until="load")
            page.click("h1")
            for key in ("2", "Enter", "Enter", " ", "2"):      # answer, check, next, flip the card, "I knew it"
                page.keyboard.press(key)
                page.wait_for_timeout(120)
            page.wait_for_timeout(1200)                         # every write landed
            shown = page.evaluate("() => !document.querySelector('.qz-done').hidden")
            kept = page.evaluate("() => window.__stored && window.__stored.done")
            page.goto(url, wait_until="load")
            page.wait_for_timeout(500)
            again = page.evaluate("() => !document.querySelector('.qz-done').hidden")
            took_focus = page.evaluate("() => document.activeElement === document.querySelector('.qz-done')")
            browser.close()
    finally:
        server.shutdown()
    assert errors == []
    assert shown is True and kept is True                       # the last write is the finished state
    assert again is True                                       # opened again: the results
    assert took_focus is False        # without a user's action (in the viewer's frame: a permissions policy violation)

"""
A script graph's pause in headless Chromium (PC-6.2; skipped without a browser): the real stylesheets and modules of
the interface on a page with a top bar and a chat bar, a fake engine client (no engine: every request that leaves the
page's own server is refused). Checked where node's fake DOM cannot look:
  - the dock sits under the top bar and never covers the chat bar, on a computer and on a phone (no sideways scroll);
  - the card is styled in the light and the dark theme (its own surface and accent rail, readable text);
  - the keyboard: Tab reaches the card's controls in order, Escape folds the card and gives the focus to its toggle;
    a new pause never takes the focus from what the person is typing.
"""

from __future__ import annotations

import json
import threading
from functools import partial
from http.server import ThreadingHTTPServer

import pytest

from tests.interface.test_app_shell import INTERFACE, _browser, _Quiet

playwright = pytest.importorskip("playwright.sync_api")

STYLES = ("tokens.css", "layout.css", "dialogs.css", "composer.css")
PAUSES = [
    {"request_id": "r1", "conversation_id": "c1", "chat_title": "Release notes 0757", "graph": "release_review",
     "node": "draft_plan", "when": "before", "question": "Approve the release plan before it is applied?",
     "expires_in_s": 540, "state": {"topic": "0757", "plan": "1. bump the version\n2. write the notes\n" * 12,
                                    "tries": 1, "mode": "fast", "reviewers": ["owner"]},
     "editable": ["plan", "tries", "mode"],
     "types": {"plan": {"type": "string"}, "tries": {"type": "integer"}, "mode": {"enum": ["fast", "deep"]}}},
    {"request_id": "r2", "conversation_id": "c2", "chat_title": "Nightly data", "graph": "data_clean", "node": "drop_rows",
     "when": "after", "question": "Keep the result?", "expires_in_s": 90, "state": {"rows": 120}, "editable": []},
]
HARNESS = """
<!DOCTYPE html><html data-theme="%(theme)s"><head><base href="/">%(links)s</head>
<body><div class="app" style="display:flex;height:100vh"><main class="main" style="flex:1;display:flex;flex-direction:column">
<header class="topbar" style="height:52px;display:flex;align-items:center;padding:0 16px;border-bottom:1px solid var(--border)">
<span>Chat</span></header><section style="flex:1"></section>
<footer class="composer-area" style="padding:12px 16px 18px"><textarea id="typing" style="width:100%%;height:%(bar)spx"></textarea></footer>
</main></div></body></html>
"""
START = """async (pauses) => {
  const watch = await import("/js/components/graph_pause_watch.js");
  const client = { calls: [], async request(path) { return path === "/api/graphs/pending" ? { pauses } : {}; },
    async resolvePermission(...args) { this.calls.push(args); return { ok: true }; } };
  window.__client = client;
  watch.startGraphPauses({ client, handlers: {} });
  for (let i = 0; i < 50 && document.querySelectorAll(".gp-card").length < pauses.length; i += 1) {
    await new Promise((resolve) => setTimeout(resolve, 50));
  }
  await new Promise((resolve) => setTimeout(resolve, 400));          // the card's entrance
}"""
MEASURE = """() => { const box = (s) => document.querySelector(s).getBoundingClientRect();
  const card = document.querySelector(".gp-card"); const style = getComputedStyle(card);
  return { dock: box(".gp-dock").toJSON(), topbar: box(".topbar").toJSON(), bar: box(".composer-area").toJSON(),
    scrollX: document.documentElement.scrollWidth > window.innerWidth, cards: document.querySelectorAll(".gp-card").length,
    background: style.backgroundColor, color: style.color, rail: getComputedStyle(card, "::before").backgroundImage,
    folded: document.querySelectorAll(".gp-card.collapsed").length, focus: document.activeElement.id }; }"""


@pytest.fixture(scope="module")
def site():
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Quiet, directory=str(INTERFACE)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with playwright.sync_playwright() as p:
            browser = _browser(p)
            yield browser, f"http://127.0.0.1:{server.server_address[1]}"
            browser.close()
    finally:
        server.shutdown()


def open_harness(site, theme="dark", width=1280, height=800, bar=60, pauses=PAUSES):
    """A page of the interface's origin with a top bar, a chat bar and the pauses shown; (context, page)."""
    browser, origin = site
    context = browser.new_context(color_scheme=theme, viewport={"width": width, "height": height})
    context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(origin) else route.abort())
    page = context.new_page()
    page.goto(f"{origin}/js/state/app_state.js", wait_until="domcontentloaded")    # same origin, no app started
    links = "".join(f'<link rel="stylesheet" href="css/{name}">' for name in STYLES)
    page.evaluate("(html) => { document.open(); document.write(html); document.close(); }",
                  HARNESS % {"theme": theme, "links": links, "bar": bar})
    page.wait_for_load_state("load")
    page.focus("#typing")
    page.evaluate(START, pauses)
    return context, page


@pytest.mark.parametrize("width,height", [(1280, 800), (390, 760)])
def test_the_dock_sits_under_the_top_bar_and_never_covers_the_chat_bar(site, width, height):
    context, page = open_harness(site, width=width, height=height, bar=90)
    try:
        state = page.evaluate(MEASURE)
        assert state["cards"] == 2 and state["folded"] == 1          # the second pause comes folded
        assert state["dock"]["top"] >= state["topbar"]["bottom"]
        assert state["dock"]["bottom"] <= state["bar"]["top"]        # ends above the chat bar, scrolls inside
        assert state["scrollX"] is False and state["focus"] == "typing"   # nothing taken from the person typing
    finally:
        context.close()


@pytest.mark.parametrize("theme,surface", [("dark", "rgb(48, 47, 44)"), ("light", "rgb(255, 254, 251)")])
def test_the_card_follows_the_theme(site, theme, surface):
    context, page = open_harness(site, theme=theme)
    try:
        state = page.evaluate(MEASURE)
        assert state["background"] == surface and "gradient" in state["rail"]
        assert state["color"] == ("rgb(236, 232, 224)" if theme == "dark" else "rgb(40, 37, 31)")
    finally:
        context.close()


def test_the_keyboard_reaches_the_card_and_escape_folds_it(site):
    context, page = open_harness(site)
    try:
        page.focus(".gp-card .gp-chat")
        names = []
        for _ in range(4):
            page.keyboard.press("Tab")
            names.append(page.evaluate("() => document.activeElement.className || document.activeElement.tagName"))
        assert names[0].startswith("icon-button gp-toggle") and names[1] == "SUMMARY"
        page.focus(".gp-card input[type=number]")
        page.keyboard.press("Escape")
        state = page.evaluate("""() => ({ folded: document.querySelector(".gp-card").classList.contains("collapsed"),
          focus: document.activeElement.className, expanded: document.querySelector(".gp-toggle").getAttribute("aria-expanded") })""")
        assert state == {"folded": True, "focus": "icon-button gp-toggle", "expanded": "false"}
        page.keyboard.press("Enter")                                  # the toggle opens it again
        assert page.evaluate("() => document.querySelector('.gp-card').classList.contains('collapsed')") is False
        assert json.loads(page.evaluate("() => JSON.stringify(window.__client.calls)")) == []
    finally:
        context.close()

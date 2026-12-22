"""
The context ring's panel (interface/js/components/context_panel.js, the owner 2026-12-22): a click on the ring of
the chat bar opens "Context usage" like Claude Code's /context, with "Compact" inside it (the ring no longer
compacts at once).

  - the view (node): the split by part is scaled to the measured total and adds up to it, every part gets at least
    one square, the room kept for the answer is part of the empty space, a chat with no number says so;
  - the controller (node): the measured event after a call keeps the split, model and reserve of the estimate before
    it; a new chat clears them;
  - in headless Chromium on the real chat bar (Composer + ChatController, the app's stylesheets): a click opens the
    panel above the ring and loads its stylesheet only then, the ring stays exactly as it was, "Compact" inside calls
    POST /api/conversations/{id}/compact and closes the panel, Escape closes it and gives the focus back to the ring,
    a chat with no live split asks GET .../context; during an answer the button is off. Screenshots (light, dark,
    phone width, Italian) go to $CONTEXT_PANEL_SHOTS when it is set (never committed).
"""

from __future__ import annotations

import os
import re
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from tests.interface.test_interface_hardening import CONTROLLER_HARNESS, needs_node, run_node

INTERFACE = Path(__file__).resolve().parents[2] / "interface"


@needs_node
def test_the_view_scales_the_split_to_the_measured_total():
    out = run_node("""
globalThis.document = { documentElement: { lang: "en" }, getElementById: () => null };
const { contextView, apportion } = await import("__JS__/components/context_panel.js");
const usage = { used: 6000, window: 10000, measured: true, model: "qwen3:8b", reserve: 1500,
  breakdown: { system: 2000, tools: 1000, memories: 0, documents: 3, turn_context: 200, conversation: 1500, tool_results: 300 },
  archived_items: 4, archived_tokens: 900 };
const view = contextView(usage);
const parts = Object.fromEntries(view.parts.map((p) => [p.id, p]));
const sum = (key, ids) => ids.reduce((a, id) => a + (parts[id]?.[key] || 0), 0);
const used = ["system", "tools", "documents", "turn_context", "conversation", "tool_results"];
console.log(JSON.stringify({
  ids: view.parts.map((p) => p.id), percent: view.percent, measured: view.measured, model: view.model,
  usedTokens: sum("tokens", used), cells: view.parts.reduce((a, p) => a + p.cells, 0),
  reserve: parts.reserve.tokens, free: parts.free.tokens, tiny: parts.documents.cells, archived: view.archived,
  noSplit: contextView({ used: 500, window: 1000 }).parts.map((p) => p.id),
  route: contextView(null, { available: true, num_ctx: 4000, total: 1000, model: "m",
    parts: [{ id: "system", tokens: 600 }, { id: "conversation", tokens: 400 }] }).parts.map((p) => [p.id, p.tokens]),
  empty: contextView(null, { available: false, conversation: 321, messages: 3 }),
  over: contextView({ used: 12000, window: 10000, breakdown: { conversation: 12000 } }).parts.map((p) => [p.id, p.cells]),
  apportion: apportion([1, 1, 1], 10),
}));
""")
    assert out["ids"] == ["system", "tools", "documents", "turn_context", "conversation", "tool_results", "free", "reserve"]
    assert out["percent"] == 60 and out["measured"] is True and out["model"] == "qwen3:8b"
    assert out["usedTokens"] == 6000                         # the estimate's split scaled to the model's count
    assert out["cells"] == 100 and out["tiny"] == 1          # a 3-token part still has its square
    assert out["reserve"] == 1500 and out["free"] == 2500
    assert out["archived"] == {"items": 4, "tokens": 900}
    assert out["noSplit"] == ["used", "free"]                # no split known: the total only
    assert out["route"] == [["system", 600], ["conversation", 400], ["free", 3000]]
    assert out["empty"]["window"] == 0 and out["empty"]["saved"] == 321 and out["empty"]["parts"] == []
    assert out["over"] == [["conversation", 100], ["free", 0]]
    assert sum(out["apportion"]) == 10


@needs_node
def test_the_measured_event_keeps_the_split_of_its_estimate():
    out = run_node(CONTROLLER_HARNESS + """
const meter = { hidden: false, title: "", classList: { toggle() {} }, style: { setProperty() {} },
  querySelector: () => ({ textContent: "" }) };
composer.contextMeter = meter;
controller.updateContextMeter({ used: 900, window: 4096, breakdown: { system: 500, conversation: 400 }, model: "m", reserve: 512 });
controller.updateContextMeter({ used: 1000, window: 4096, measured: true });
const kept = controller.lastContextUsage;
controller.updateContextMeter({ used: 300, window: 4096 });            // another chat opened (memory clock)
const other = controller.lastContextUsage;
controller.updateContextMeter(null);
console.log(JSON.stringify({ kept, other, cleared: controller.lastContextUsage, title: meter.title }));
""")
    assert out["kept"] == {"used": 1000, "window": 4096, "measured": True, "breakdown": {"system": 500, "conversation": 400},
                           "model": "m", "reserve": 512}
    assert out["other"] == {"used": 300, "window": 4096} and out["cleared"] is None


PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">{links}
<style>body {{ margin: 0; }} .main {{ display: flex; flex-direction: column; height: 100vh; }} .chat-column {{ flex: 1; }}</style>
</head><body class="{body}">
<main class="main"><div class="chat-column" id="chat-column"></div>
<footer class="composer-area"><div class="status-line" id="status-line" hidden><span class="status-text"></span></div>
<div class="composer" id="composer"></div></footer></main>
<div class="dialog-layer" id="dialog-layer"></div><div class="toast-layer" id="toast-layer"></div>
<script src="vendor/marked.min.js"></script><script src="vendor/purify.min.js"></script></body></html>"""

SETUP = r"""
async ({ language, live }) => {
  const i18n = await import("/js/i18n/index.js");
  await i18n.setLanguage(language);
  const { appState } = await import("/js/state/app_state.js");
  const { Composer } = await import("/js/components/composer.js");
  const { arrangeComposer } = await import("/js/components/composer_menus.js");
  const { ChatController } = await import("/js/chat_controller.js");
  const calls = [];
  const client = {
    request: async (path, options = {}) => { calls.push([path, options.method || "GET"]);
      return path.endsWith("/compact") ? { message: "Compacted" } : {}; },
    contextBreakdown: async (id) => { calls.push([`/api/conversations/${id}/context`, "GET"]);
      return { available: true, num_ctx: 32768, total: 9100, model: "qwen3:8b", messages: 12,
        parts: [{ id: "system", tokens: 3100 }, { id: "tools", tokens: 2400 }, { id: "conversation", tokens: 3600 }] }; },
    warmState: async () => null,
  };
  const composer = new Composer({ client, onSend() {}, onStop() {} });
  try { arrangeComposer(composer); } catch (_) { /* the plain row */ }
  const chatView = { renderMessages() {}, showWelcome() {}, scrollToBottom() {}, isNearBottom: () => true, column: {} };
  const controller = new ChatController({ client, chatView, composer });
  appState.set({ currentConversationId: "c1", busy: false });
  composer.textarea.value = "";
  if (live) {
    controller.updateContextMeter({ used: 20480, window: 32768, model: "qwen3:8b", reserve: 4096,
      breakdown: { system: 3900, tools: 2600, memories: 900, documents: 1200, turn_context: 700, conversation: 7400, tool_results: 3300 },
      archived_items: 6, archived_tokens: 5400 });
    controller.updateContextMeter({ used: 21950, window: 32768, measured: true, archived_items: 6, archived_tokens: 5400 });
  } else {
    controller.updateContextMeter({ used: 9400, window: 32768 });
  }
  window.__calls = calls; window.__appState = appState;
  const ring = document.getElementById("context-meter");
  const box = ring.getBoundingClientRect();
  return { ring: [box.width, box.height], styles: [...document.querySelectorAll("link[rel=stylesheet]")].filter((l) => l.href.includes("context_panel")).length };
}
"""


def _browser(p):
    from tests.interface.test_composer_plus import _browser as launch

    return launch(p)


def _links() -> str:
    html = (INTERFACE / "index.html").read_text(encoding="utf-8")
    return "".join(re.findall(r'<link rel="stylesheet" href="css/[^"]+\.css">', html))


def _open(page, port, *, language="en", live=True, theme="light", body=""):
    html = PAGE.format(links=_links(), body=body)
    page.route("**/context_panel_page.html", lambda route: route.fulfill(status=200, content_type="text/html", body=html))
    page.goto(f"http://127.0.0.1:{port}/context_panel_page.html", wait_until="load")
    page.evaluate(f"document.documentElement.setAttribute('data-theme', '{theme}')")
    return page.evaluate(SETUP, {"language": language, "live": live})


def _shot(page, name):
    folder = os.environ.get("CONTEXT_PANEL_SHOTS")
    if folder:
        Path(folder).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(folder) / f"{name}.png"))


def test_the_ring_opens_the_panel_with_compact_inside():
    playwright = pytest.importorskip("playwright.sync_api")
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Quiet, directory=str(INTERFACE)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    try:
        with playwright.sync_playwright() as p:
            browser = _browser(p)
            page = browser.new_page(viewport={"width": 1200, "height": 800})
            before = _open(page, port)
            assert before["styles"] == 0                                        # nothing loaded before the click
            page.click("#context-meter")
            page.wait_for_selector("#context-panel .context-cell")
            page.wait_for_timeout(950)                                         # the filling plays once
            after = page.evaluate("""() => {
              const panel = document.getElementById("context-panel");
              const ring = document.getElementById("context-meter").getBoundingClientRect();
              const box = panel.getBoundingClientRect();
              return { role: panel.getAttribute("role"), expanded: document.getElementById("context-meter").getAttribute("aria-expanded"),
                ring: [ring.width, ring.height], above: box.bottom <= ring.top, cells: panel.querySelectorAll(".context-cell").length,
                rows: [...panel.querySelectorAll(".context-legend-row")].map((r) => r.dataset.part),
                badge: panel.querySelector(".context-panel-badge").textContent, total: panel.querySelector(".context-panel-total").textContent,
                compact: panel.querySelector(".context-panel-compact").disabled, calls: __calls.slice(),
                styles: [...document.querySelectorAll("link[rel=stylesheet]")].filter((l) => l.href.includes("context_panel")).length };
            }""")
            _shot(page, "context_panel_light")
            assert after["role"] == "dialog" and after["expanded"] == "true" and after["above"]
            assert after["ring"] == before["ring"]                              # the chat bar's ring is untouched
            assert after["cells"] == 100 and after["styles"] == 1
            assert after["rows"] == ["system", "tools", "memories", "documents", "turn_context", "conversation",
                                     "tool_results", "free", "reserve"]
            assert after["badge"] == "Measured by the model" and after["total"].startswith("22")
            assert after["compact"] is False and after["calls"] == []           # a live split: no request
            # Escape closes and gives the focus back to the ring
            page.keyboard.press("Escape")
            closed = page.evaluate("() => ({ gone: !document.getElementById('context-panel'), "
                                   "focus: document.activeElement?.id, expanded: document.getElementById('context-meter').getAttribute('aria-expanded') })")
            assert closed == {"gone": True, "focus": "context-meter", "expanded": "false"}
            # during an answer "Compact" is off; after it, inside the panel, it compacts the chat and closes the panel
            page.click("#context-meter")
            page.wait_for_selector("#context-panel")
            page.evaluate("() => __appState.set({ busy: true })")
            assert page.evaluate("() => document.querySelector('.context-panel-compact').disabled") is True
            page.evaluate("() => __appState.set({ busy: false })")
            page.click(".context-panel-compact")
            page.wait_for_function("() => !document.getElementById('context-panel')")
            assert ["/api/conversations/c1/compact", "POST"] in page.evaluate("() => __calls")
            # a click outside closes it
            page.click("#context-meter")
            page.wait_for_selector("#context-panel")
            page.mouse.click(40, 40)
            assert page.evaluate("() => !document.getElementById('context-panel')")
            # dark theme, a phone, Italian, a chat just opened (the split asked to the engine)
            for theme, width, language, live, name in (("dark", 1200, "en", True, "context_panel_dark"),
                                                        ("light", 390, "it", True, "context_panel_phone_it"),
                                                        ("dark", 1200, "it", False, "context_panel_opened_chat_it")):
                page = browser.new_page(viewport={"width": width, "height": 800})
                _open(page, port, language=language, live=live, theme=theme)
                page.click("#context-meter")
                page.wait_for_selector("#context-panel .context-legend-row")
                page.wait_for_timeout(950)
                state = page.evaluate("""() => { const box = document.getElementById("context-panel").getBoundingClientRect();
                  return { inside: box.left >= 0 && box.right <= innerWidth, calls: __calls.slice(),
                    title: document.getElementById("context-panel-title").textContent }; }""")
                _shot(page, name)
                assert state["inside"], name
                assert state["calls"] == ([] if live else [["/api/conversations/c1/context", "GET"]]), name
                assert state["title"] == ("Uso del contesto" if language == "it" else "Context usage")
            browser.close()
    finally:
        server.shutdown()


class _Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass

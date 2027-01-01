"""
P2-1 (TODO item 83): the streaming render of an answer appends instead of rebuilding, and shows the same text.

Headless Chromium (Playwright; skipped when not installed) on the real components/turn_views.js served statically:
  - reasoning appended chunk by chunk = the whole reasoning (a text node grows; before: textContent rewritten);
  - an answer streamed in small pieces with an open code block that later closes, then more text: while streaming
    the open block grows by appending to its text node, and the text shown at every step equals a render from
    scratch of the same text (newlines aside); the final render is the full one, as before.
"""

from __future__ import annotations

import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

INTERFACE = Path(__file__).resolve().parents[2] / "interface"
playwright = pytest.importorskip("playwright.sync_api")


class _Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


CHECK = r"""
async () => {
  const { AssistantTurnView } = await import("/js/components/turn_views.js");
  const { enhanceCodeBlocks, renderMarkdown } = await import("/js/utils/markdown.js");
  const fresh = (text) => { const node = renderMarkdown(text); enhanceCodeBlocks(node, null, false); return node; };
  const view = new AssistantTurnView({ avatarUrl: "" });
  document.body.append(view.root);
  const pieces = [];
  for (let i = 0; i < 200; i++) pieces.push("think " + i + ". ");
  pieces.forEach((piece) => view.appendThinking(piece));
  const thinkingOk = view.currentSegment().thinkingText.textContent === pieces.join("");
  const answer = "Intro text.\n\n```js\n" + Array.from({ length: 120 }, (_, i) => "let v" + i + " = " + i + ";\n").join("")
    + "```\n\nAfter the block, **bold** words.\n";
  const segment = view.currentSegment();
  const flat = (node) => node.textContent.replace(/\s+/g, " ").trim();
  let mismatches = 0, appended = 0;
  for (let i = 0; i < answer.length; i += 7) {
    segment.text = answer.slice(0, i + 7);
    const before = segment.stream && segment.stream.openCode;
    view.renderText(segment, true);
    if (before && segment.stream.openCode === before) appended++;
    if (flat(segment.stream.root) !== flat(fresh(segment.text))) { mismatches++; if (!window.firstBad) window.firstBad = [i, flat(segment.stream.root).slice(-120), flat(fresh(segment.text)).slice(-120)]; }
  }
  return { thinkingOk, mismatches, appended, firstBad: window.firstBad };
}
"""


def test_streaming_appends_and_shows_the_same_text(tmp_path):
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Quiet, directory=str(INTERFACE)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with playwright.sync_playwright() as p:
            try:
                browser = p.chromium.launch()
            except Exception as exc:                       # no browser build installed
                pytest.skip(f"headless Chromium not available: {exc}")
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{server.server_address[1]}/index.html", wait_until="domcontentloaded")
            out = page.evaluate(CHECK)
            browser.close()
    finally:
        server.shutdown()
    assert out["thinkingOk"]
    assert out["mismatches"] == 0, out["firstBad"]
    assert out["appended"] > 50                             # the open block grew without being rebuilt

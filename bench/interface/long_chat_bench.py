"""
Opening a long chat in the running interface (P2-1): time until its turns are laid out, with and without
content-visibility:auto on the turns, and the cost of a full style + layout pass (a window resize).
    python bench/interface/long_chat_bench.py <conversation id> [url]
Read-only: opens the chat in a headless browser, sends nothing.
"""

import json
import sys

from playwright.sync_api import sync_playwright

CHAT = sys.argv[1]
URL = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8781/"
CSS = ".messages .turn { content-visibility: auto; contain-intrinsic-size: auto 400px; }"
MEASURE = r"""
async (css) => {
  if (css) { const style = document.createElement("style"); style.textContent = css; document.head.append(style); }
  const turns = () => document.querySelectorAll(".turn").length;
  const t0 = performance.now();
  location.hash = "#/c/" + CHAT_ID;
  while (turns() < 20 && performance.now() - t0 < 20000) await new Promise((r) => setTimeout(r, 20));
  await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
  const shown = performance.now() - t0;
  const t1 = performance.now();
  document.body.style.width = "1199px"; document.body.offsetHeight; document.body.style.width = "";
  document.body.offsetHeight;
  return { turns: turns(), shown_ms: Math.round(shown), relayout_ms: Math.round((performance.now() - t1) * 10) / 10,
           nodes: document.getElementsByTagName("*").length };
}
""".replace("CHAT_ID", json.dumps(CHAT))
with sync_playwright() as p:
    out = {}
    for label, css in (("before", ""), ("after", CSS), ("before", ""), ("after", CSS)):
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        page.goto(URL, wait_until="networkidle")
        out.setdefault(label, []).append(page.evaluate(MEASURE, css))
        browser.close()
print(json.dumps(out, indent=1))

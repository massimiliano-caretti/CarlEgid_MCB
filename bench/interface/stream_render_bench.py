"""
Streaming render cost of an assistant turn in a real browser (P2-1, TODO item 83): headless Chromium on the running
interface (default http://127.0.0.1:8771/), the real components/turn_views.js, no engine call.

  thinking   N chunks of reasoning appended (appendThinking), total main-thread ms
  code       an answer with one long code block still open, rendered as the 60 ms timer would (renderStreaming on
             every K chunks), total ms and the cost of the last render
Prints JSON. Run it before and after a change of turn_views.js:  python bench/interface/stream_render_bench.py
"""

import json
import sys

from playwright.sync_api import sync_playwright

URL = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8771/"
BENCH = r"""
async () => {
  const { AssistantTurnView } = await import("/js/components/turn_views.js");
  const view = new AssistantTurnView({ client: null, onOpenCanvas: null, avatarUrl: "" });
  document.body.append(view.root);
  const out = {};
  let t0 = performance.now();
  for (let i = 0; i < 6000; i++) view.appendThinking("reasoning step " + i + " about the problem. ");
  out.thinking_6000_chunks_ms = Math.round(performance.now() - t0);
  const segment = view.currentSegment();
  segment.text = "Here is the code:\n\n```python\n";
  t0 = performance.now();
  let last = 0;
  for (let i = 0; i < 3000; i++) {
    segment.text += "    value_" + i + " = compute(value_" + (i - 1) + ", " + i + ")\n";
    if (i % 5 === 4) { const s = performance.now(); view.renderText(segment, true); last = performance.now() - s; }
  }
  out.open_code_3000_lines_ms = Math.round(performance.now() - t0);
  out.open_code_last_render_ms = Math.round(last * 10) / 10;
  view.root.remove();
  return out;
}
"""
with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page()
    page.goto(URL, wait_until="networkidle")
    runs = [page.evaluate(BENCH) for _ in range(3)]
    browser.close()
print(json.dumps({key: sorted(run[key] for run in runs)[1] for key in runs[0]}, indent=1))

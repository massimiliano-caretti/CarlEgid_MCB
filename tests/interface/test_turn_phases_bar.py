"""
Where a turn's time went on the Run page (C4, interface/js/components/turn_phases_bar.js): one bar segment per phase
with time, sized by its share; each segment says its numbers on hover and on keyboard focus (title, aria-label and the
live detail line); the legend gives every number as text; a split the backend did not report is "unknown" with a note.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.interface.test_review_interface import FAKE_DOM, JS, needs_node, run_node  # noqa: E402,F401

SETUP = """
const { renderTurnPhases } = await import("__JS__/components/turn_phases_bar.js");
const segments = (root) => walk(root).filter((n) => n.classList.contains("turn-phase"));
const legend = (root) => walk(root).filter((n) => n.tagName === "LI").map((n) => n.textContent);
"""


@needs_node
def test_javascript_syntax():
    for name in ("components/turn_phases_bar.js", "components/run_view.js"):
        result = subprocess.run(["node", "--check", str(JS / name)], capture_output=True, text=True, timeout=30)
        assert result.returncode == 0, result.stderr


@needs_node
def test_the_bar_shows_each_phase_with_its_numbers():
    out = run_node(SETUP + """
const root = renderTurnPhases({ total_s: 20, waiting_s: 5, prefill_s: 0.6, decode_s: 6, model_unsplit_s: 0, tools_s: 4,
  permission_s: 0, overhead_s: 4.4, prompt_tokens: 1200, prompt_new_tokens: 900, decoded_tokens: 300,
  prefill_tokens_per_s: 1500, decode_tokens_per_s: 50, model_calls: 1, unsplit_calls: 0,
  by_tool: [{ name: "run_tests", calls: 1, seconds: 3 }, { name: "read_file", calls: 2, seconds: 1 }] });
const parts = segments(root);
const decode = parts.find((n) => n.dataset.phase === "decode");
decode.dispatchEvent({ type: "focus" });
const detail = walk(root).find((n) => n.classList.contains("turn-phases-detail"));
console.log(JSON.stringify({
  phases: parts.map((n) => n.dataset.phase), styles: parts.map((n) => n.getAttribute("style")),
  focusable: parts.every((n) => n.getAttribute("tabindex") === "0" && n.getAttribute("aria-label") === n.getAttribute("title")),
  decodeLabel: decode.getAttribute("aria-label"), detail: detail.textContent, live: detail.getAttribute("aria-live"),
  group: root.getAttribute("role"), legend: legend(root), text: root.textContent,
}));
""")
    # no time waiting for approval, no unsplit model time: left out
    assert out["phases"] == ["waiting", "prefill", "decode", "tools", "overhead"]
    assert out["styles"][0] == "flex: 0.2500 1 0" and out["styles"][2] == "flex: 0.3000 1 0"
    assert out["focusable"] and out["group"] == "group"
    assert out["decodeLabel"] == "Writing: 6.0 s · 300 tokens · 50 tokens/s" == out["detail"] and out["live"] == "polite"
    assert "Reading the prompt: 0.6 s · 900 prompt tokens · 1500 tokens/s" in out["legend"]
    assert "Tools: 4.0 s · run_tests 3.0 s (1), read_file 1.0 s (2)" in out["legend"]
    assert "Where the time went 20 s" in out["text"] and "unknown" not in out["text"]


@needs_node
def test_an_unreported_split_is_unknown_not_guessed():
    out = run_node(SETUP + """
const root = renderTurnPhases({ total_s: null, waiting_s: null, prefill_s: null, decode_s: null, model_unsplit_s: 4,
  tools_s: 1, permission_s: null, overhead_s: null, prompt_tokens: 500, prompt_new_tokens: null, decoded_tokens: 80,
  prefill_tokens_per_s: null, decode_tokens_per_s: null, model_calls: 2, unsplit_calls: 2, by_tool: [] });
console.log(JSON.stringify({ phases: segments(root).map((n) => n.dataset.phase), legend: legend(root),
  text: root.textContent, empty: renderTurnPhases(null) === null
    && renderTurnPhases({ model_calls: 0, by_tool: [] }) === null }));
""")
    assert out["phases"] == ["unsplit", "tools"]                       # only measured parts are drawn
    assert "Reading the prompt: unknown" in out["legend"] and "Writing: unknown" in out["legend"]
    assert "Model (split not reported): 4.0 s · 2 model calls" in out["legend"]
    assert "the model time is not divided" in out["text"] and "the bar shows the measured parts" in out["text"]
    assert out["empty"]

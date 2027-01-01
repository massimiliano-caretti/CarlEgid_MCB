"""
The measured capability matrix in the model card (EV-8, interface/js/components/model_selector.js modelCardSections,
engine/llm/catalogue/model_tasks.py) in node with the fake DOM of test_artifacts_interface.py: one block per weights
digest, runtime and context window (never summed), each cell with its state, its sample size n and its freshness; an
empty cell reads "untested", an unknown update time is said, never shown as a date.
"""

from __future__ import annotations

from tests.interface.test_artifacts_interface import needs_node, run_node


@needs_node
def test_the_card_shows_each_identity_apart_with_n_and_freshness():
    out = run_node(r"""
const { modelCardSections, taskCellText } = await import("__JS__/components/model_selector.js");
const now = Date.now() / 1000;
const cell = (state, extra = {}) => ({ state, n: 0, turns: 0, measured: false, success_rate: null, updated_at: null, ...extra });
const tasks = { min_samples: 8, rows: [
  { digest: "96f38c742e0a", runtime: "ollama", context: "8k", updated_at: now - 7200, cells: {
    coding: cell("verified", { n: 9, turns: 9, measured: true, success_rate: 0.78, updated_at: now - 7200 }),
    chat: cell("untested"), tools: cell("unsupported") } },
  { digest: "1a2b3c4d5e6f", runtime: "llamacpp", context: "32k", updated_at: now - 86400, cells: {
    coding: cell("failed", { n: 2, turns: 2, updated_at: now - 86400 }) } },
  { digest: "unknown", runtime: "unknown", context: "unknown", updated_at: null, cells: {
    coding: cell("verified", { n: 4, turns: 4 }) } }] };
const sections = modelCardSections({ machine: "gpu8", tasks });
console.log(JSON.stringify({ text: sections[1].textContent,
  empty: taskCellText(undefined, 8), few: taskCellText(cell("verified", { n: 3, turns: 3, updated_at: now - 60 }), 8),
  only: taskCellText(cell("unverified", { n: 2 }), 8) }));
""")
    text = out["text"]
    assert "Weights 96f38c742e0a, ollama, context 8k" in text and "Weights 1a2b3c4d5e6f, llamacpp, context 32k" in text
    assert "Weights unknown, unknown, context unknown" in text                  # the rows before EV-8, never mixed
    assert "verified: 78% success · n = 9 · 2 hours ago" in text and "failed · n = 2 · yesterday" in text
    assert "untested" in text and "unsupported (the model declares no tool calls)" in text
    assert "last update unknown" in text
    assert out["empty"] == "untested"
    assert out["few"].startswith("verified: not enough data for a rate (3 of 8) · n = 3 · ")
    assert out["only"] == "unverified only · n = 2 · last update unknown"

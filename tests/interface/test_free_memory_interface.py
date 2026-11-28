"""
Settings > Health > Memory (I217 M4 b): "Free idle memory now" sends POST /api/system/release and says what went
("Freed: Python kernels (2), Ollama models (qwen3.5:4b)") or that nothing was idle.
"""

from __future__ import annotations

from tests.interface.test_review_interface import needs_node, run_node


@needs_node
def test_the_button_releases_and_reports():
    out = run_node("""
const { renderHealthSettings } = await import("__JS__/components/health_settings.js");
const answers = [
  { released: [{ name: "Python kernels", freed: 2 }, { name: "Terminals", freed: 0 }, { name: "Ollama models", freed: ["qwen3.5:4b"] }] },
  { released: [{ name: "Python kernels", freed: 0 }, { name: "Ollama models", freed: [] }] },
];
const calls = [];
const client = { request: async (url, options) => { calls.push({ url, method: options?.method }); return answers.shift(); } };
const body = document.createElement("div");
renderHealthSettings(body, client);
const button = walk(body).find((n) => n.tagName === "BUTTON" && n.textContent === "Free idle memory now");
const shown = [];
for (const _ of [1, 2]) {
  button.click();
  await new Promise((resolve) => setTimeout(resolve, 0));
  shown.push(walk(body).filter((n) => n.tagName === "P").map((n) => n.textContent).find((x) => x.startsWith("Freed") || x.startsWith("Nothing")));
}
console.log(JSON.stringify({ calls, texts: shown }));
""")
    assert out["calls"] == [{"url": "/api/system/release", "method": "POST"}] * 2
    assert out["texts"] == ["Freed: Python kernels (2), Ollama models (qwen3.5:4b)",
                            "Nothing to free: what is loaded is in use or already free"]

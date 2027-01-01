"""
UNS-6: the Model Arena page (interface/js/components/model_arena_page.js, model_arena_view.js, model_arena_api.js) in
node with the fake DOM and engine client of test_artifacts_interface.py: its stylesheet is fetched only when it opens and
it never polls; a run sends the form's fields once and fills both columns from the stream (answers as plain text, never
HTML); blind mode shows "Model A" / "Model B" until the vote, which reveals the names and the numbers and refreshes the
win table; nothing at start-up loads it (the index's static module graph, the start-up catalog).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from tests.interface.test_artifacts_interface import needs_node, run_node

ROOT = Path(__file__).resolve().parents[2]
PAGE_SETUP = r"""
const head = new FakeNode("head");
head.append = function (...nodes) { FakeNode.prototype.append.call(this, ...nodes); nodes.forEach((n) => n.dispatch("load")); };
document.head = head;
const CATALOG = { models: [{ name: "alpha:4b" }, { name: "beta:8b" }], running: false, wins: { pairs: [], models: [] },
  defaults: { temperature: 0.7, max_tokens: 512, temperature_limit: 2, max_tokens_limit: 8192, prompt_chars: 20000, system_chars: 8000 } };
const METRICS = { ttft_ms: 420, tokens_per_s: 31.5, prompt_tokens: 12, output_tokens: 6, load_ms: 1500, total_ms: 900,
  context: 4096, planned_mb: 4004, model_vram_mb: 5120, gpu_percent: 100, gpu_peak_mb: 5600, gpu_total_mb: 8192, warm: false };
const inputNamed = (root, name) => walk(root).find((n) => n.attrs.name === name);
const sent = [];
const stream = (events) => {
  globalThis.fetch = async (url, options) => { sent.push({ url, body: JSON.parse(options.body) }); return { ok: true, events }; };
};
const withStream = (client) => Object.assign(client, { readEventStream: async (response, onEvent) => { response.events.forEach(onEvent); } });
const pageRoot = () => walk(document.body).find((n) => n.className.includes("model-arena-page"));
"""


def run_page(script: str) -> dict:
    return run_node(PAGE_SETUP + script)


@needs_node
def test_the_style_loads_only_on_open_and_nothing_is_polled():
    out = run_page("""
const client = withStream(fakeClient({ "/api/model-arena/catalog": CATALOG }));
const before = head.children.length;
const { openModelArenaPage } = await import("__JS__/components/model_arena_page.js");
const afterImport = head.children.length;
const page = await openModelArenaPage(client);
await new Promise((r) => setTimeout(r, 50));
const again = await openModelArenaPage(client);
const open = document.body.classList.contains("model-arena-page-open");
page.close();
console.log(JSON.stringify({ before, afterImport, styles: head.children.map((n) => n.attrs.href), calls: client.calls.map((c) => c.path),
  same: again === page, open, closed: !document.body.classList.contains("model-arena-page-open") }));
""")
    assert out["before"] == 0 and out["afterImport"] == 0 and out["styles"] == ["css/model_arena_page.css"]
    # the leaderboard and the evaluation lab (LAB-1), once drawn
    assert out["calls"] == ["/api/model-arena/catalog", "/api/model-arena/ratings", "/api/lab"]
    assert out["same"] and out["open"] and out["closed"]


@needs_node
def test_a_run_fills_both_columns_as_plain_text_and_the_vote_counts():
    out = run_page("""
const client = withStream(fakeClient({ "/api/model-arena/catalog": CATALOG,
  "/api/model-arena/runs/r1/vote": { run_id: "r1", vote: "b", blind: false, models: { a: "alpha:4b", b: "beta:8b" }, metrics: {},
    wins: { pairs: [{ first: "alpha:4b", second: "beta:8b", first_wins: 0, second_wins: 1, ties: 0, votes: 1 }],
            models: [{ name: "beta:8b", wins: 1, losses: 0, ties: 0, votes: 1, win_rate: 1 }] } } }));
stream([{ type: "start", run_id: "r1", blind: false, together: false, models: { a: "alpha:4b", b: "beta:8b" } },
  { type: "phase", slot: "a", state: "loading" }, { type: "delta", slot: "a", text: "<img src=x onerror=alert(1)> Rayleigh", thinking: "" },
  { type: "result", slot: "a", metrics: METRICS }, { type: "delta", slot: "b", text: "Scattering.", thinking: "first, light" },
  { type: "result", slot: "b", metrics: { ...METRICS, warm: true } }, { type: "done", run_id: "r1", votable: true, restored: {} }]);
const { openModelArenaPage } = await import("__JS__/components/model_arena_page.js");
const page = await openModelArenaPage(client);
const root = pageRoot();
inputNamed(root, "prompt").value = "Why is the sky blue?";
inputNamed(root, "model_a").value = "alpha:4b"; inputNamed(root, "model_b").value = "beta:8b";
await buttonsNamed(root, "Compare")[0].click(); await tick(); await tick();
const answers = byClass(root, "arena-answer").map((n) => n.textContent);
const titles = byClass(root, "arena-column-title").map((n) => n.textContent);
const html = walk(root).some((n) => n._html !== undefined && n._html.includes("onerror"));
const text = walk(root).map((n) => n.textContent).join(" ");
const voteShown = !byClass(root, "arena-vote")[0].hidden;
await buttonsNamed(root, "B is better")[0].click(); await tick();
const wins = byClass(root, "arena-table").length;
page.close();
console.log(JSON.stringify({ sent, answers, titles, html, voteShown, wins, numbers: text.includes("31.5") && text.includes("already loaded"),
  vote: client.calls.filter((c) => c.path.endsWith("/vote")).map((c) => c.body), reasoning: text.includes("first, light") }));
""")
    assert out["sent"] == [{"url": "http://engine/api/model-arena/run", "body": {
        "prompt": "Why is the sky blue?", "model_a": "alpha:4b", "model_b": "beta:8b", "system": "", "temperature": 0.7,
        "max_tokens": 512, "think": False, "blind": False}}]
    assert out["answers"] == ["<img src=x onerror=alert(1)> Rayleigh", "Scattering."] and out["html"] is False
    assert out["titles"] == ["alpha:4b", "beta:8b"] and out["numbers"] and out["reasoning"]
    assert out["voteShown"] and out["vote"] == [{"choice": "b"}] and out["wins"] == 2


@needs_node
def test_blind_mode_reveals_the_names_and_numbers_with_the_vote():
    out = run_page("""
const client = withStream(fakeClient({ "/api/model-arena/catalog": CATALOG,
  "/api/model-arena/runs/r2/vote": { run_id: "r2", vote: "tie", blind: true, models: { a: "beta:8b", b: "alpha:4b" },
    metrics: { a: METRICS, b: METRICS }, wins: { pairs: [], models: [] } } }));
stream([{ type: "start", run_id: "r2", blind: true, together: false }, { type: "delta", slot: "a", text: "one", thinking: "" },
  { type: "result", slot: "a", stopped: "", failed: false }, { type: "delta", slot: "b", text: "two", thinking: "" },
  { type: "result", slot: "b", stopped: "", failed: false }, { type: "done", run_id: "r2", votable: true, restored: {} }]);
const { openModelArenaPage } = await import("__JS__/components/model_arena_page.js");
const page = await openModelArenaPage(client);
const root = pageRoot();
inputNamed(root, "prompt").value = "hi"; inputNamed(root, "blind").checked = true;
inputNamed(root, "model_a").value = "alpha:4b"; inputNamed(root, "model_b").value = "beta:8b";
await buttonsNamed(root, "Compare")[0].click(); await tick(); await tick();
const before = byClass(root, "arena-column-title").map((n) => n.textContent);
const numbersBefore = walk(root).map((n) => n.textContent).join(" ").includes("31.5");
await buttonsNamed(root, "Tie")[0].click(); await tick();
const after = byClass(root, "arena-column-title").map((n) => n.textContent);
const numbersAfter = walk(root).map((n) => n.textContent).join(" ").includes("31.5");
page.close();
console.log(JSON.stringify({ before, after, numbersBefore, numbersAfter, blind: sent[0].body.blind }));
""")
    assert out["blind"] is True and out["before"] == ["Model A", "Model B"] and not out["numbersBefore"]
    assert out["after"] == ["beta:8b", "alpha:4b"] and out["numbersAfter"]


def test_nothing_of_the_page_loads_at_start_up():
    import importlib.util

    spec = importlib.util.spec_from_file_location("serve_interface", ROOT / "interface" / "serve_interface.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    graph = server.module_graph(ROOT / "interface", "js/main.js")
    assert not [name for name in graph if "model_arena_" in name]
    html = (ROOT / "interface" / "index.html").read_text(encoding="utf-8")
    assert "model_arena_page" not in html and 'id="open-model-arena"' in html
    start_up = json.loads((ROOT / "interface" / "i18n" / "it.json").read_text(encoding="utf-8"))
    page = json.loads((ROOT / "interface" / "i18n" / "pages" / "model_arena" / "it.json").read_text(encoding="utf-8"))
    assert page and not set(page) & set(start_up) and "Model Arena" in start_up
    shell = (ROOT / "interface" / "js" / "components" / "app_shell.js").read_text(encoding="utf-8")
    assert re.search(r'import\("\./model_arena_page\.js"\)', shell)

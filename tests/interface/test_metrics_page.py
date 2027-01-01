"""
The live metrics page (interface/js/components/metrics_page.js and its metrics_* modules) in node with the fake DOM
and engine client of test_artifacts_interface.py, fed with an answer the engine's own code builds
(engine/maintenance/live_metrics.py with fakes: no GPU, no server):

- one GET /api/system/metrics-live per refresh, every 2 s by default; none while the page is hidden, paused or
  closed; the interval can be changed; nothing of the page loads at start-up and its catalog is its own;
- every number explains itself (data-tip, on hover and on keyboard focus, one role="tooltip"); the states are an
  icon and a word; a call opens into its details (aria-expanded / aria-controls); "Problems only" and the engine
  filter; the Strata card; a value the engine does not know reads "—" (never "unknown", never a guess);
- an answer that fails says "Not updating" and keeps the last numbers; the other pages close when the page opens.
"""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from types import SimpleNamespace

from tests.interface.test_artifacts_interface import needs_node, run_node

ROOT = Path(__file__).resolve().parents[2]
JS = ROOT / "interface" / "js" / "components"
STRATA = ROOT / "tests" / "fixtures" / "strata" / "metrics_idle.json"


def snapshot() -> dict:
    """An answer of the engine's own code: a few calls (ok, failed, stopped; Ollama and llama-server with MTP), a
    GPU, llama-server's slots, its MoE placement and a Strata server."""
    from engine.llm.speeds import inference_metrics
    from engine.maintenance import engine_probes, live_metrics, strata_metrics
    from tests.unit.maintenance.test_live_metrics import FINAL, GPUS, SYSTEM
    from tests.unit.maintenance.test_live_monitor import FakeSampler, runner, services

    store = inference_metrics.reset()
    try:
        for index, (engine, outcome) in enumerate((("ollama", "ok"), ("llama-server", "ok"), ("ollama", "error"),
                                                   ("llama-server", "stopped"), ("llama-server", "ok"))):
            call = store.begin("qwen3:8b" if engine == "ollama" else "Qwen3-30B-A3B", "chat" if index % 2 else
                               "API vscode", True, 8192)
            for _ in range(3 if outcome != "error" else 0):
                call.piece()
            call.final = FINAL if outcome == "ok" else None
            call.end(engine, outcome, "ConnectError" if outcome == "error" else "")
        store.begin("qwen3:8b", "chat", True, 8192).piece()
        snap = asyncio.run(live_metrics.snapshot(
            services(), runner(running=[{"conversation": "c1", "model": "qwen3:8b", "phase": "generating",
                                         "num_ctx": 8192, "context_used": 2048, "tokens_per_s": 30.0}]),
            FakeSampler(GPUS, SYSTEM), engine_probes.ProbeCache(), requests=50,
            api_log=SimpleNamespace(enabled=False, total=0)))
    finally:
        inference_metrics.reset()
    snap["servers"]["llama_server"].update(slots=[{"id": 0, "n_ctx": 32768, "tokens": 9300, "processing": False,
                                                   "speculative": True, "cached": 8700, "fill": 0.2838}],
                                           kv_cache_usage=0.2838, speculation="mtp")
    snap["servers"]["strata"] = {"url": strata_metrics.DEFAULT_URL, "reachable": True,
                                 **strata_metrics.normalise(json.loads(STRATA.read_text(encoding="utf-8")))}
    snap["moe"] = {"model": "Qwen3-30B-A3B", "experts": 128, "gpu_layers": 2, "ram_layers": 2, "gpu_expert_mb": 583.0,
                   "ram_expert_mb": 583.0, "layers": [{"layer": index, "where": "ram" if index < 2 else "gpu",
                                                      "expert_mb": 291.5, "runs": 1} for index in range(4)]}
    return snap


PAGE_SETUP = r"""
document.createElementNS = (ns, tag) => new FakeNode(tag);
FakeNode.prototype.after = function (node) { const p = this.parentNode; const i = p.children.indexOf(this);
  node.remove?.(); node.parentNode = p; p.children.splice(i + 1, 0, node); };
Object.defineProperty(FakeNode.prototype, "nextElementSibling", { get() { const p = this.parentNode;
  return p ? p.children[p.children.indexOf(this) + 1] || null : null; } });
Object.defineProperty(FakeNode.prototype, "firstElementChild", {
  get() { return this._first ?? this.children[0] ?? null; }, set(v) { this._first = v; } });
FakeNode.prototype.contains = function (node) { return walk(this).includes(node); };
FakeNode.prototype.removeAttribute = function (name) { delete this.attrs[name]; };
const matchOne = (n, s) => s.startsWith("[") ? n.attrs?.[s.slice(1, -1)] != null
  : s.startsWith("#") ? n.id === s.slice(1) || n.attrs?.id === s.slice(1) : matches(n, s);
FakeNode.prototype.closest = function (selector) { const parts = selector.split(",").map((s) => s.trim());
  for (let n = this; n; n = n.parentNode) if (n.attrs && parts.some((s) => matchOne(n, s))) return n; return null; };
const head = new FakeNode("head");
head.append = function (...nodes) {
  FakeNode.prototype.append.call(this, ...nodes); nodes.forEach((n) => n.dispatch("load")); };
document.head = head;
const timers = [];
globalThis.setTimeout = (fn, ms) => { timers.push({ fn, ms, cleared: false, ran: false }); return timers.length; };
globalThis.clearTimeout = (id) => { if (timers[id - 1]) timers[id - 1].cleared = true; };
const pending = () => timers.filter((t) => !t.cleared && !t.ran);
const fire = async () => { const t = pending().at(-1); t.ran = true; await t.fn(); };
const stored = {};
globalThis.localStorage = { getItem: (k) => stored[k] ?? null, setItem: (k, v) => { stored[k] = v; } };
const warnings = [];
console.warn = (...args) => warnings.push(args.map(String).join(" "));
const text = (root) => walk(root).map((n) => n._text).filter(Boolean).join(" | ");
const page_root = () => byClass(document.body, "metrics-page")[0];
"""


def run_page(script: str, snap: dict | None = None) -> dict:
    return run_node(PAGE_SETUP + f"const SNAP = {json.dumps(snap or snapshot())};\n" + script)


@needs_node
def test_a_turn_that_waits_for_the_model_says_so_and_for_how_long():
    snap = snapshot()
    snap["monitor"]["turns"]["running"] = [{"conversation": "c2", "model": "qwen3:8b", "waiting_slot": False,
                                            "waiting_model_s": 12.5}]
    out = run_page("""
const { openMetricsPage } = await import("__JS__/components/metrics_page.js");
const page = await openMetricsPage(fakeClient({ "/api/system/metrics-live": SNAP }));
console.log(JSON.stringify({ lines: byClass(page_root(), "metrics-running-meta").map((n) => n.textContent), warnings }));
""", snap)
    assert "Waiting for the model 12.5 s" in out["lines"][0]


@needs_node
def test_one_request_per_refresh_and_none_while_hidden_paused_or_closed():
    out = run_page("""
const client = fakeClient({ "/api/system/metrics-live": SNAP });
const { openMetricsPage } = await import("__JS__/components/metrics_page.js");
const afterImport = head.children.length;
const page = await openMetricsPage(client);
const opened = { calls: client.calls.length, styles: head.children.map((n) => n.attrs.href),
  open: document.body.classList.contains("metrics-page-open"), next: pending().map((t) => t.ms) };
await fire();
const afterTick = { calls: client.calls.length, next: pending().map((t) => t.ms) };
document.hidden = true; document.dispatchEvent({ type: "visibilitychange" });
const hidden = pending().length;
document.hidden = false; document.dispatchEvent({ type: "visibilitychange" });
await fire();
const root = page_root();
const pause = buttonsNamed(root, "Pause")[0];
await pause.click();
const paused = { pending: pending().length, pressed: pause.attrs["aria-pressed"], label: pause.textContent,
  state: byClass(root, "metrics-state")[0].textContent };
await buttonsNamed(root, "Resume")[0].click();
const select = walk(root).find((n) => n.tagName === "select" && n.attrs["aria-label"] === "Refresh every");
select.value = "5"; await select.dispatch("change");
await fire();
const every = { next: pending().map((t) => t.ms), stored: stored["carlegid.metrics.interval"] };
page.close();
console.log(JSON.stringify({ afterImport, opened, afterTick, hidden, paused, every, warnings,
  calls: client.calls.map((c) => c.path), closed: { pending: pending().length,
  open: document.body.classList.contains("metrics-page-open"), children: root.children.length } }));
""")
    assert out["afterImport"] == 0 and out["opened"]["styles"] == ["css/metrics_page.css"]
    assert out["opened"]["calls"] == 1 and out["opened"]["open"] and out["opened"]["next"] == [2000]
    assert out["afterTick"] == {"calls": 2, "next": [2000]}
    assert out["hidden"] == 0
    assert out["paused"] == {"pending": 0, "pressed": "true", "label": "Resume", "state": "Paused"}
    assert out["every"] == {"next": [5000], "stored": "5"}
    assert set(out["calls"]) == {"/api/system/metrics-live?requests=50"} and len(out["calls"]) == 4
    assert out["closed"] == {"pending": 0, "open": False, "children": 0} and out["warnings"] == []


@needs_node
def test_every_number_explains_itself_and_a_call_opens_into_its_details():
    out = run_page("""
const client = fakeClient({ "/api/system/metrics-live": SNAP });
const { openMetricsPage } = await import("__JS__/components/metrics_page.js");
const page = await openMetricsPage(client);
const root = page_root();
const focusable = walk(root).filter((n) => n.attrs.tabindex === "0");
const unexplained = focusable.filter((n) => !n.attrs["data-tip"]).map((n) => n.className);
const tile = focusable.find((n) => n.className.includes("metrics-tile"));
await root.dispatch("focusin", { target: tile });
const tip = byClass(root, "metrics-tip")[0];
const tooltip = { role: tip.attrs.role, hidden: tip.hidden, same: tip.textContent === tile.attrs["data-tip"],
  described: Boolean(tile.attrs["aria-describedby"]) };
await root.dispatch("focusout", {});
const hiddenAgain = tip.hidden;
const legendButton = buttonsNamed(root, "Legend")[0];
await legendButton.click();
const legend = { expanded: legendButton.attrs["aria-expanded"], shown: !byClass(root, "metrics-legend")[0].hidden };
const openers = byClass(root, "metrics-open");
await openers[0].click();
const opener = byClass(root, "metrics-open")[0];
const detail = byClass(root, "metrics-detail-row")[0];
const drill = { expanded: opener.attrs["aria-expanded"], controls: opener.attrs["aria-controls"] === detail?.attrs.id,
  text: text(detail) };
const box = walk(root).find((n) => n.tagName === "input" && n.attrs.type === "checkbox");
box.checked = true; await box.dispatch("change", { target: box });
const problems = byClass(root, "metrics-open").length;
box.checked = false; await box.dispatch("change", { target: box });
const engine = walk(root).find((n) => n.tagName === "select" && n.attrs["aria-label"] === "Engine");
engine.value = "ollama"; await engine.dispatch("change");
const ollama = byClass(root, "metrics-open").length;
const all = text(root);
page.close();
console.log(JSON.stringify({ focusable: focusable.length, unexplained, tooltip, hiddenAgain, legend, drill, problems,
  ollama, openers: openers.length, all, warnings }));
""")
    assert out["focusable"] > 20 and out["unexplained"] == []
    assert out["tooltip"] == {"role": "tooltip", "hidden": False, "same": True, "described": True}
    assert out["hiddenAgain"] and out["legend"] == {"expanded": "true", "shown": True}
    assert out["openers"] == 5 and out["drill"]["expanded"] == "true" and out["drill"]["controls"]
    assert "Reused from the cache" in out["drill"]["text"] and "Whole call" in out["drill"]["text"]
    assert out["problems"] == 2 and out["ollama"] == 2                 # the failed and the stopped call; Ollama's two
    text = out["all"]
    for words in ("Live speed", "Time to first token", "Drafting acceptance", "Speed and latency", "Cache and drafting",
                  "Machine", "Engines", "Inkling-2-Mini-SQ-10.strata", "5,768 of 131.1k (4%)", "DFlash 2 not loaded",
                  "Experts: GPU or RAM", "KV cache per llama-server slot", "—", "Good", "Watch"):
        assert words in text, words
    assert out["warnings"] == []


@needs_node
def test_an_engine_that_knows_nothing_reads_a_dash_and_a_failed_read_keeps_the_numbers():
    empty = {"version": None, "time": 1796790000.0, "monitor": None, "servers": {"llama_server": None, "vllm": None,
             "strata": None}, "moe": None, "saved": None, "cost_ms": 0.4,
             "api_monitor": {"enabled": False, "total": 0, "keeps_bodies": False},
             "inference": {"since": 1796790000.0, "live_tokens_per_s": None, "running": [], "totals": {},
                           "engines": {}, "histograms": {}, "drafters": [], "records": [],
                           "waiting": {"turn_slots": None, "gpu_admission": 0, "total": 0}}}
    out = run_page("""
let fail = false;
const client = fakeClient({ "/api/system/metrics-live": () => {
  if (fail) throw new Error("engine stopped");
  return SNAP; } });
const { openMetricsPage } = await import("__JS__/components/metrics_page.js");
const page = await openMetricsPage(client);
const root = page_root();
const before = text(root);
const tiles = () => byClass(root, "metrics-tile").map((n) => n.textContent);
const shown = tiles();
fail = true;
await page.refresh();
const state = byClass(root, "metrics-state")[0].textContent;
const kept = JSON.stringify(tiles()) === JSON.stringify(shown) && shown.length > 0;
page.close();
console.log(JSON.stringify({ before, state, kept, warnings }));
""", empty)
    assert "—" in out["before"] and "No model call since the engine started" in out["before"]
    assert "unknown" not in out["before"]                              # owner 2026-12-10: a dash, not a word
    assert "The API monitor is off" in out["before"]
    assert out["state"] == "Not updating: engine stopped" and out["kept"] and out["warnings"] == []


def test_nothing_of_the_page_loads_at_start_up_and_the_pages_close_each_other():
    import importlib.util

    spec = importlib.util.spec_from_file_location("serve_interface", ROOT / "interface" / "serve_interface.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    graph = server.module_graph(ROOT / "interface", "js/main.js")
    assert not [name for name in graph if "metrics_" in name]
    html = (ROOT / "interface" / "index.html").read_text(encoding="utf-8")
    assert "metrics_page" not in html and '<button class="sidebar-link" id="open-metrics" hidden>' in html
    start_up = json.loads((ROOT / "interface" / "i18n" / "it.json").read_text(encoding="utf-8"))
    page = json.loads((ROOT / "interface" / "i18n" / "pages" / "metrics" / "it.json").read_text(encoding="utf-8"))
    assert len(page) > 200 and not set(page) & set(start_up) and "Live metrics" in start_up
    leaving = {}
    for source in JS.glob("*_page.js"):
        found = re.search(r'const LEAVING = "([^"]+)"', source.read_text(encoding="utf-8"))
        if found:
            leaving[source.stem] = {part.strip() for part in found.group(1).split(",")}
    assert all("#open-metrics" in parts for name, parts in leaving.items()
               if name not in ("metrics_page", "artifacts_page")), leaving
    assert {"#open-api-monitor", "#open-training", "#open-model-hub", "#new-chat"} <= leaving["metrics_page"]
    sources = [path.read_text(encoding="utf-8") for path in JS.glob("metrics_*.js")]
    css = (ROOT / "interface" / "css" / "metrics_page.css").read_text(encoding="utf-8")
    assert not any(re.search(r"""(import|from)\s*\(?["']https?:""", source) for source in sources)   # no CDN
    assert "url(http" not in css and "prefers-reduced-motion" in css and "forced-colors" in css


@needs_node
def test_an_unread_ollama_is_not_none_loaded_and_a_lone_measure_is_a_dot():
    snap = snapshot()
    snap["monitor"]["ollama"] = "unreachable"
    snap["monitor"]["gpu"]["resident"] = []
    snap["monitor"]["gpu"]["holders"] = {"requests": 0, "generation_running": False, "generations_waiting": 0,
                                         "background": []}
    out = run_page("""
const client = fakeClient({ "/api/system/metrics-live": () => SNAP });
const { openMetricsPage } = await import("__JS__/components/metrics_page.js");
const page = await openMetricsPage(client);
const drawn = text(page_root());
const { sparkline } = await import("__JS__/components/metrics_charts.js");
const spark = sparkline({ label: "first word" });
spark.update([null, 0.4, null, null, 2.5, 0.3]);
const line = walk(spark.node).find((n) => (n.attrs.class || "") === "metrics-spark-line").attrs.d;
page.close();
console.log(JSON.stringify({ drawn, line }));
""", snap)
    assert "Ollama's loaded models were not read: Ollama does not answer." in out["drawn"]
    assert "No model loaded now." not in out["drawn"]                   # unknown is never "none"
    assert "No request is using the GPU now" in out["drawn"] and "the GPU is free" not in out["drawn"]
    assert out["line"].startswith("M48,") and "l0.1,0" in out["line"]   # the lone 0.4 drawn as a dot

"""
UNS-21: the API monitor page (interface/js/components/api_monitor_page.js, api_monitor_view.js) in node with the fake
DOM and engine client of test_artifacts_interface.py: one snapshot when it opens, then the engine's stream (no
polling), closed while the page is hidden or paused and when it closes; the tables and their filters; nothing of it
loads at start-up.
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
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const V1RECORD = (fields) => ({ started: 1764000000, endpoint: "POST /v1/embeddings", client: "OpenAI/Python 1.99.0",
  caller: "local", model: "bge-m3", status: 200, stream: false, ttft_ms: null, total_ms: 42.5, prompt_tokens: 7,
  completion_tokens: 0, error: "", ...fields });
const SNAPSHOT = { enabled: true, size: 500, kept: 2, total: 2, since: 1764000000,
  records: [V1RECORD({ endpoint: "POST /v1/completions", model: "carlegid", status: 400, error: "prompt is required" }), V1RECORD({})],
  window: [{ endpoint: "POST /v1/embeddings", model: "bge-m3", count: 1, errors: 0, total_p50_ms: 42.5, total_p95_ms: 42.5,
             ttft_p50_ms: null, ttft_p95_ms: null, prompt_tokens: 7, completion_tokens: 0 }],
  lifetime: [{ endpoint: "POST /v1/embeddings", model: "bge-m3", count: 9, errors: 1, total_mean_ms: 1500, ttft_mean_ms: null,
               prompt_tokens: 70, completion_tokens: 0 }] };
const follows = [];
const follow = (client, onSnapshot, signal) => new Promise((resolve) => {
  const entry = { onSnapshot, signal, ended: false };
  follows.push(entry);
  signal.addEventListener("abort", () => { entry.ended = true; resolve(); });
});
const text = (root) => walk(root).map((n) => n.textContent).join(" ");
const rows = (root, name) => byClass(root, name).flatMap((table) => walk(table).filter((n) => n.tagName === "tr")).length - 1;
"""


def run_page(script: str) -> dict:
    return run_node(PAGE_SETUP + script)


@needs_node
def test_one_snapshot_then_the_stream_closed_while_hidden_paused_or_closed():
    out = run_page("""
const client = fakeClient({ "/api/api-monitor": SNAPSHOT });
const before = head.children.length;
const { openApiMonitorPage } = await import("__JS__/components/api_monitor_page.js");
const afterImport = head.children.length;
const page = await openApiMonitorPage(client, { follow });
const styles = head.children.map((n) => n.attrs.href);
const opened = follows.length;
document.hidden = true; document.dispatchEvent({ type: "visibilitychange" });
const hiddenEnded = follows[0].ended;
document.hidden = false; document.dispatchEvent({ type: "visibilitychange" });
const reopened = follows.length;
const root = walk(document.body).find((n) => n.className.includes("api-monitor-page"));
await buttonsNamed(root, "Pause")[0].click();
const pausedEnded = follows[1].ended;
await buttonsNamed(root, "Resume")[0].click();
follows[2].onSnapshot({ ...SNAPSHOT, kept: 3, total: 3, records: [V1RECORD({ endpoint: "POST /v1/audio/speech" }), ...SNAPSHOT.records] });
const live = text(root);
page.close();
await wait(5);
console.log(JSON.stringify({ before, afterImport, styles, opened, hiddenEnded, reopened, pausedEnded, follows: follows.length,
  closedEnded: follows[2].ended, calls: client.calls.map((c) => c.path), live: live.includes("POST /v1/audio/speech") && live.includes("3 of the last 500"),
  open: document.body.classList.contains("api-monitor-page-open") }));
""")
    assert out["before"] == 0 and out["afterImport"] == 0 and out["styles"] == ["css/api_monitor_page.css"]
    assert out["calls"] == ["/api/api-monitor?limit=200"]                # one GET, then only the stream
    assert out["opened"] == 1 and out["hiddenEnded"] and out["reopened"] == 2
    assert out["pausedEnded"] and out["follows"] == 3 and out["closedEnded"]
    assert out["live"] and out["open"] is False


@needs_node
def test_the_tables_and_their_filters():
    out = run_page("""
const client = fakeClient({ "/api/api-monitor": SNAPSHOT });
const { openApiMonitorPage } = await import("__JS__/components/api_monitor_page.js");
const page = await openApiMonitorPage(client, { follow });
const root = walk(document.body).find((n) => n.className.includes("api-monitor-page"));
const all = rows(root, "api-monitor-records");
const groupText = text(byClass(root, "api-monitor-groups")[0]);
const box = walk(root).find((n) => n.tagName === "input" && n.attrs.type === "checkbox");
box.checked = true; await box.dispatch("change");
const errors = rows(root, "api-monitor-records");
const errorText = text(byClass(root, "api-monitor-records")[0]);
await buttonsNamed(root, "Since the start")[0].click();
const lifetimeText = text(byClass(root, "api-monitor-groups")[0]);
const select = byClass(root, "api-monitor-select")[0];
box.checked = false; await box.dispatch("change");
select.value = "POST /v1/embeddings"; await select.dispatch("change");
const filtered = rows(root, "api-monitor-records");
page.close();
console.log(JSON.stringify({ all, errors, errorText, groupText, lifetimeText, filtered,
  options: walk(select).filter((n) => n.tagName === "option").map((n) => n.attrs.value ?? n.value) }));
""")
    assert out["all"] == 2 and out["errors"] == 1 and "prompt is required" in out["errorText"]
    assert "42.5 ms / 42.5 ms" not in out["groupText"] and "43 ms / 43 ms" in out["groupText"] and "7 / 0" in out["groupText"]
    assert "1.5 s" in out["lifetimeText"] and "9" in out["lifetimeText"]
    assert out["filtered"] == 1


def test_nothing_of_the_page_loads_at_start_up():
    import importlib.util

    spec = importlib.util.spec_from_file_location("serve_interface", ROOT / "interface" / "serve_interface.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    graph = server.module_graph(ROOT / "interface", "js/main.js")
    assert not [name for name in graph if "api_monitor_" in name]
    html = (ROOT / "interface" / "index.html").read_text(encoding="utf-8")
    assert "api_monitor_page" not in html and 'id="open-api-monitor" data-feature="api" hidden' in html
    start_up = json.loads((ROOT / "interface" / "i18n" / "it.json").read_text(encoding="utf-8"))
    page = json.loads((ROOT / "interface" / "i18n" / "pages" / "api_monitor" / "it.json").read_text(encoding="utf-8"))
    assert page and not set(page) & set(start_up)
    shell = (ROOT / "interface" / "js" / "components" / "app_shell.js").read_text(encoding="utf-8")
    assert re.search(r'import\("\./api_monitor_page\.js"\)', shell) and re.search(r'import\("\./training_page\.js"\)', shell)

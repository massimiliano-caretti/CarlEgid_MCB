"""
PC-5.4: the guided path of the Training page (interface/js/components/training_guided*.js and its switch in
training_page.js) in node with the fake DOM and engine client of test_artifacts_interface.py. The steps' states come
from what the engine says (no store): the address's choices, the dataset's facts, the run's row, the gate's record.
The data step checks, prepares and confirms the examples only on clicks; the plan is checked on a click; a run starts
only after the confirmation, with a guided name; a reload on a run's address resumes at its step without a single
call that starts anything; the base model suggested fits the GPU; the switch loads the guided module on demand and
the guided page never asks GET /api/training/gates (the one call that may start a gate by itself).
"""

from __future__ import annotations

from tests.interface.test_artifacts_interface import needs_node, run_node
from tests.interface.test_training_page import PAGE_SETUP

GUIDED_SETUP = PAGE_SETUP + r"""
const text = (root) => walk(root).map((n) => n._text).join(" ");
const RAW = { path: "/home/me/chats.jsonl", name: "chats.jsonl", exists: true, kind: "file", ready: false };
const READY = { path: "/data/training/datasets/chats-1", name: "chats-1", exists: true, kind: "folder", ready: true,
  train: 90, validation: 10, manifest: true, has_sample: true, sample: "**user**: hello", sample_read: false,
  unread: "x" };
const CHECK = { path: RAW.path, ready: false, facts: RAW, format: { detected: "alpaca", kind: "chat" },
  rows: { read: 40, kept: 38, dropped: 2 }, splits: { train: 34, validation: 4 }, tokens: { median: 40, max: 300 },
  problems: [{ code: "not_ready", level: "block", fix: "prepare" },
             { code: "dropped", level: "warn", fix: "prepare", count: 2,
               reasons: [{ reason: "empty turn", count: 2 }] },
             { code: "few_rows", level: "warn", fix: "more_data", count: 38, wanted: 100 }], notes: [] };
const PLAN = { operation: "plan", plan: { ok: true, method: "qlora", device: "cuda", dtype: "bf16", estimated_mb: 5200,
  budget_mb: 7000 }, report: { speed: { hours: 1.5, total_steps: 120 } }, dataset: { train: 90, validation: 10 } };
const GPU_CATALOG = { ...CATALOG, models: [
    { path: "/m/qwen-0.6b", name: "Qwen3-0.6B", model_type: "qwen3", size_gb: 1.2 },
    { path: "/m/qwen-1.7b", name: "Qwen3-1.7B-Instruct", model_type: "qwen3", size_gb: 3.4 },
    { path: "/m/qwen-8b", name: "Qwen3-8B", model_type: "qwen3", size_gb: 16.4 },
    { path: "/m/bge", name: "bge-m3", model_type: "xlm-roberta", size_gb: 2.2 }],
  devices: { gpus: [{ index: 0, name: "RTX 4060", total_mb: 8188 }], count: 1, default: "this_gpu",
    modes: [{ id: "this_gpu", available: true, reason: "" }] } };
const EMPTY_STATE = { runs: [], active: "", queue: [], queue_running: false };
const posts = (client) => client.calls.filter((c) => c.method !== "GET").map((c) => c.path);
const stepStateNames = (root) => byClass(root, "guided-step").map((n) => n.className.split(" ")
  .find((c) => c.startsWith("state-")));
"""


@needs_node
def test_the_steps_come_from_the_engine_and_the_address():
    out = run_node(GUIDED_SETUP + """
const s = await import("__JS__/components/training_guided_state.js");
const names = (m) => s.stepStates(m).map((step) => step.state);
const ready = { ...READY, sample_read: true };
const finished = { handle: "guided-chats-ab12-20261210_101010", status: "finished", export: null };
const better = { record: { status: "finished", verdict: "better" }, lock: { allowed: true } };
const planned = { data: "/d", base: "/m", plan: PLAN, facts: ready };
planned.planKey = s.planKey(planned);
console.log(JSON.stringify({
  address: s.addressOf({ data: "/d a", base: "/m", run: "", queued: "", name: "" }),
  parsed: s.parseAddress("#/training/guided?data=%2Fd%20a&run=r-1"),
  bare: s.parseAddress("#/training/guided"),
  name: s.runName("/x/My Chats.v2.jsonl", 12345),
  empty: names({}), raw: names({ facts: RAW }), ready: names({ data: "/d", facts: ready }),
  unread: names({ data: "/d", facts: READY }), planned: names(planned),
  stale: names({ ...planned, base: "/other" }),
  running: names({ run: "r", row: { status: "running" } }),
  done: names({ run: "r", row: finished }), judged: names({ run: "r", row: finished, gate: better }),
  exported: names({ run: "r", row: { ...finished, export: { status: "finished" } }, gate: better }),
  reasons: s.stepStates({}).map((step) => step.reason),
  shown: [s.shownStep(s.stepStates({ run: "r", row: finished })), s.shownStep(s.stepStates({}), 3)],
  gpu: s.suggestBase(GPU_CATALOG.models, GPU_CATALOG.devices),
  cpu: s.suggestBase(GPU_CATALOG.models, { gpus: [] }).model.name,
  none: s.suggestBase([{ name: "bge", model_type: "bert", size_gb: 1 }], GPU_CATALOG.devices),
  problem: s.problemView(CHECK.problems[1]), unknown: s.problemView({ code: "odd", level: "info" }).text,
}));
""")
    assert out["address"] == "#/training/guided?data=%2Fd+a&base=%2Fm"
    assert out["parsed"] == {"data": "/d a", "base": "", "run": "r-1", "queued": "", "name": ""}
    assert set(out["bare"].values()) == {""}
    assert out["name"].startswith("guided-My_Chats_v2-") and len(out["name"]) <= 32
    assert out["empty"] == ["now", "later", "later", "later", "later"]
    assert out["raw"] == out["unread"] == out["empty"]                 # the examples not read: data stays "now"
    assert out["ready"] == ["done", "now", "later", "later", "later"]
    assert out["planned"] == ["done", "done", "now", "later", "later"]
    assert out["stale"] == out["ready"]                               # another base model: the plan is checked again
    assert out["running"] == ["done", "done", "now", "later", "later"]
    assert out["done"] == ["done", "done", "done", "now", "later"]
    assert out["judged"] == ["done", "done", "done", "done", "now"]
    assert out["exported"] == ["done"] * 5
    assert out["reasons"][0] == "" and "confirm its examples" in out["reasons"][1]
    assert "evaluation gate first" in out["reasons"][4]
    assert out["shown"] == [3, 3]
    assert out["gpu"]["model"]["name"] == "Qwen3-1.7B-Instruct" and "RTX 4060" in out["gpu"]["reason"]
    assert out["cpu"] == "Qwen3-0.6B" and out["none"] is None
    assert out["problem"] == {"level": "warn", "text": "2 rows cannot be used.",
                              "fix": "Prepare a clean training copy: your files are not changed.",
                              "details": "empty turn (2)"}
    assert out["unknown"] == "odd"


@needs_node
def test_from_a_raw_file_to_a_started_run_only_on_clicks():
    out = run_node(GUIDED_SETUP + """
let facts = RAW, started = 0;
const client = fakeClient({ "/api/training/catalog": GPU_CATALOG, "/api/training/state": EMPTY_STATE,
  "/api/training/guided/dataset/check": CHECK,
  "/api/training/guided/dataset/prepare": () => ({ folder: READY.path, cached: false, summary: {}, facts: READY }),
  "/api/training/guided/dataset/sample-read": () => ({ sha256: "a".repeat(64),
    facts: { ...READY, sample_read: true } }),
  "/api/training/guided/dataset": () => facts,
  "/api/training/plan": PLAN,
  "/api/training/start": () => { started += 1; return { started: { handle: "guided-chats-1-20261210_1" } }; },
  "/api/training/runs/": { args: {} } });
const { guidedView } = await import("__JS__/components/training_guided.js");
const full = [];
const view = guidedView(client, GPU_CATALOG, { pollMs: 10, onFull: (args) => full.push(args) });
document.body.append(view.element);
view.show(); await tick(); await tick();
const seen = [stepStateNames(view.element)];
const input = walk(view.element).find((n) => n.attrs.name === "guided-data");
input.value = RAW.path; await input.dispatch("change"); await tick();
const checkFirst = buttonsNamed(view.element, "Check the data").length;
await buttonsNamed(view.element, "Check the data")[0].click(); await tick(); await tick();
const problems = text(byClass(view.element, "guided-problems")[0]);
await buttonsNamed(view.element, "Prepare it for training")[0].click(); await tick(); await tick();
const afterPrepare = { data: view.model.data, sample: text(view.element).includes("**user**: hello") };
await buttonsNamed(view.element, "I have read these examples")[0].click(); await tick(); await tick();
seen.push(stepStateNames(view.element));
const suggested = text(byClass(view.element, "guided-suggestion")[0]);
await buttonsNamed(view.element, "Use it")[0].click(); await tick();
const beforePlan = posts(client).filter((p) => p === "/api/training/plan").length;
await buttonsNamed(view.element, "Check the plan")[0].click(); await tick(); await tick();
const planned = client.calls.filter((c) => c.path === "/api/training/plan").map((c) => c.body);
await buttonsNamed(view.element, "Open all settings")[0].click();
await buttonsNamed(view.element, "Next: start the training")[0].click(); await tick();
buttonsNamed(view.element, "Start the training")[0].click(); await tick();
const beforeConfirm = started;
await buttonsNamed(layer.lastElementChild, "Start").at(-1).click(); await tick(); await tick(); await tick();
const start = client.calls.find((c) => c.path === "/api/training/start").body;
seen.push(stepStateNames(view.element));
view.dispose();
console.log(JSON.stringify({ full, states: seen, checkFirst, problems, afterPrepare, suggested, beforePlan, planned,
  beforeConfirm, started, start, posts: posts(client) }));
""")
    assert out["states"][0] == ["state-now", "state-later", "state-later", "state-later", "state-later"]
    assert out["checkFirst"] == 1
    assert "Not a training folder yet" in out["problems"] and "2 rows cannot be used." in out["problems"]
    assert "Must fix" in out["problems"] and "a few hundred is a good start" in out["problems"]
    assert out["afterPrepare"] == {"data": "/data/training/datasets/chats-1", "sample": True}
    assert out["states"][1] == ["state-done", "state-now", "state-later", "state-later", "state-later"]
    assert "Qwen3-1.7B-Instruct" in out["suggested"] and "Suggested for this computer" in out["suggested"]
    assert out["beforePlan"] == 0
    assert out["planned"] == [{"args": {"base_model": "/m/qwen-1.7b", "data": "/data/training/datasets/chats-1"}}]
    assert out["full"] == [out["planned"][0]["args"]]                  # "Open all settings" takes the choices
    assert out["beforeConfirm"] == 0 and out["started"] == 1
    assert out["start"]["confirm"] is True and out["start"]["args"]["name"].startswith("guided-chats-1-")
    assert out["start"]["args"]["base_model"] == "/m/qwen-1.7b"
    assert out["states"][2][:2] == ["state-done", "state-done"]
    assert out["posts"] == ["/api/training/guided/dataset/check", "/api/training/guided/dataset/prepare",
                            "/api/training/guided/dataset/sample-read", "/api/training/plan", "/api/training/start"]


@needs_node
def test_a_reload_on_a_run_resumes_at_its_step_and_starts_nothing():
    out = run_node(GUIDED_SETUP + """
const HANDLE = "guided-chats-ab12-20261210_101010";
location.hash = `#/training/guided?data=%2Fd&base=%2Fm&run=${HANDLE}`;
let row = { handle: HANDLE, status: "running", step: 30, total_steps: 120, loss: 1.2345, eta_s: 3600, checkpoints: [] };
const VIEW = { run: HANDLE, record: { status: "finished", verdict: "better", code: "better",
  arena: { judged: 10, won: 8, lost: 1, ties: 1 }, models: {}, samples: [] },
  lock: { allowed: true, verdict: "better", code: "better" },
  defaults: {}, sources: {}, has_adapter: true, adapter_path: `/runs/${HANDLE}/adapter`, base_folder: "/m", job: null };
const client = fakeClient({
  "/api/training/state": () => ({ runs: [row], active: row.status === "running" ? HANDLE : "", queue: [] }),
  [`/api/training/runs/${HANDLE}/config`]: { args: { data: "/d", base_model: "/m" } },
  [`/api/training/runs/${HANDLE}/gate`]: VIEW });
const { guidedView } = await import("__JS__/components/training_guided.js");
const view = guidedView(client, CATALOG, { pollMs: 10 });
view.show(); await wait(60);
const running = { states: stepStateNames(view.element),
  meter: byClass(view.element, "guided-run-meter")[0].children[0].attrs.style,
  stop: buttonsNamed(view.element, "Stop").length, polls: states(client) };
row = { ...row, status: "finished", step: 120, eta_s: null };
await wait(60);
const finished = { states: stepStateNames(view.element), polls: states(client) };
await wait(60);
const settled = states(client);
const shownExport = { primary: buttonsNamed(view.element, "Export into Ollama").length,
  publish: buttonsNamed(view.element, "Publish it to Hugging Face").length };
view.dispose();
console.log(JSON.stringify({ running, finished, settled, shownExport, posts: posts(client),
  gates: client.calls.filter((c) => c.path === "/api/training/gates").length }));
""")
    assert out["running"]["states"] == ["state-done", "state-done", "state-now", "state-later", "state-later"]
    assert out["running"]["meter"] == "width:25.0%" and out["running"]["stop"] == 1 and out["running"]["polls"] >= 2
    assert out["finished"]["states"] == ["state-done", "state-done", "state-done", "state-done", "state-now"]
    assert out["settled"] == out["finished"]["polls"]                 # nothing active: no more polls
    assert out["shownExport"] == {"primary": 1, "publish": 1}
    assert out["posts"] == [] and out["gates"] == 0                  # a reload starts nothing, not even a gate


@needs_node
def test_the_switch_loads_the_guided_path_on_demand_and_keeps_the_form():
    out = run_node(GUIDED_SETUP + """
const client = fakeClient({ "/api/training/catalog": CATALOG, "/api/training/state": EMPTY_STATE });
const { openTrainingPage } = await import("__JS__/components/training_page.js");
location.hash = "#/training";
const page = await openTrainingPage(client, { pollMs: 10 });
const root = walk(document.body).find((n) => n.className.includes("training-page") && n.tagName === "section");
const before = { guided: byClass(root, "guided").length, calls: client.calls.map((c) => c.path) };
await buttonsNamed(root, "Guided path")[0].click(); await tick(); await tick();
const shown = { guided: byClass(root, "guided").length, full: byClass(root, "training-full")[0].hidden,
  pressed: buttonsNamed(root, "Guided path")[0].attrs["aria-pressed"] };
await buttonsNamed(root, "All settings")[0].click(); await tick();
const back = { full: byClass(root, "training-full")[0].hidden,
  guidedHidden: byClass(root, "training-guided-box")[0].hidden };
page.close();
const gates = client.calls.filter((c) => c.path === "/api/training/gates").length;
console.log(JSON.stringify({ before, shown, back, gates }));
""")
    assert out["before"]["guided"] == 0
    assert out["shown"] == {"guided": 1, "full": True, "pressed": "true"}
    assert out["back"] == {"full": False, "guidedHidden": True}
    assert out["gates"] == 2                         # the full form's own looks only: never while the guided path shows

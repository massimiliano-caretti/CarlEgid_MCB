"""
PC-5.3: the evaluation gate of the Training page (interface/js/components/training_gate.js, its place in
training_runs.js and training_export.js) in node with the fake DOM and engine client of test_artifacts_interface.py:
the result card says the verdict, the win rate with its interval, the benchmark before / after and lists the samples;
a new gate asks first (the engine's 428 shown in the confirmation) and starts only after it; the export of a run
without a "better" verdict keeps "Run the export" off with the reason until "Export anyway…" is confirmed, and then
says `anyway`; a chat model's finished run shows its verdict chip and "Evaluation gate", another kind does not.
"""

from __future__ import annotations

from tests.interface.test_artifacts_interface import needs_node, run_node

SETUP = r"""
const GATE_RECORD = { status: "finished", verdict: "better", code: "better",
  models: { base: "base:1b", tuned: "tuned:1b", judge: "judge:8b" },
  arena: { judged: 12, won: 9, lost: 1, ties: 2, unjudged: 0, win_rate: 0.8333, share_lo: 0.6, share_hi: 0.98,
           sign_p: 0.0215 },
  benchmark: { chosen: true, name: "smoke", cases: 13, base_passed: 7, tuned_passed: 9, delta_points: 15.4,
               mcnemar_p: 0.5 },
  samples: [{ id: "s1", prompt: "Why is the sky blue?", base: "Because.", tuned: "Rayleigh scattering.",
              winner: "tuned",
              votes: [{ order: "base_first", vote: "B", reason: "more precise" },
                      { order: "tuned_first", vote: "A", reason: "" }] }] };
const VIEW = { run: "qwen-1", record: null, lock: { allowed: false, verdict: null, code: "no_gate" },
  defaults: { base: "base:1b", tuned: "tuned:1b", judge: "judge:8b" }, sources: { holdout: 0, eval: 30 },
  has_adapter: true, adapter_path: "/runs/qwen-1/adapter", base_folder: "/m/qwen", job: null };
const GATE_CATALOG = { models: [{ name: "base:1b", source: "ollama" }, { name: "tuned:1b", source: "steered" },
                               { name: "judge:8b", source: "ollama" }],
  benchmarks: [{ id: "smoke", cases: 13 }], settings: { auto: false, judge: "", prompts: 24, benchmark: "smoke" } };
const named = (root, name) => walk(root).find((n) => n.attrs.name === name);
FakeNode.prototype.removeAttribute = function (name) { delete this.attrs[name]; };
const text = (root) => walk(root).map((n) => n._text).join(" ");
"""


@needs_node
def test_the_result_card_tells_the_verdict_at_a_glance():
    out = run_node(SETUP + """
const { resultCard, gateBadge, lockOf, lockReason } = await import("__JS__/components/training_gate.js");
const card = resultCard(GATE_RECORD);
const widths = byClass(card, "gate-bar")[0].children.map((n) => n.style.width);
console.log(JSON.stringify({ card: text(card), className: card.className, widths,
  samples: byClass(card, "gate-sample").length, winner: byClass(card, "winner").length,
  empty: text(resultCard(null)), stopped: text(resultCard({ status: "stopped" })),
  chip: gateBadge({ verdict: "not better", win_rate: 0.4 }).textContent,
  running: gateBadge(null, { running: true, done: 3, total: 40 }).textContent,
  none: gateBadge({ verdict: null }), better: lockOf({ status: "finished", verdict: "better" }),
  locked: lockOf({ status: "finished", verdict: "inconclusive", code: "too_few" }), missing: lockOf(undefined),
  reason: lockReason(lockOf({ status: "finished", verdict: "inconclusive", code: "too_few" })) }));
""")
    assert "Better than the base" in out["card"] and "83%" in out["card"] and "sign test p 0.0215" in out["card"]
    assert "7/13 → 9/13" in out["card"] and "+15.4 points" in out["card"]
    assert "base:1b vs tuned:1b, judged by judge:8b" in out["card"] and "verdict-better" in out["className"]
    assert [float(w[:-1]) for w in out["widths"]] == [100 * 9 / 12, 100 * 2 / 12, 100 * 1 / 12]
    assert out["samples"] == 1 and out["winner"] == 1 and "Samples judged (1)" in out["card"]
    assert "No evaluation gate yet" in out["empty"] and "stopped before its verdict" in out["stopped"]
    assert "Not better than the base · 40%" in out["chip"] and out["running"] == "Gate 3/40" and out["none"] is None
    assert out["better"]["allowed"] is True
    assert out["locked"] == {"allowed": False, "verdict": "inconclusive", "code": "too_few"}
    assert out["missing"] == {"allowed": False, "verdict": None, "code": "no_gate"}
    assert "Too few decisive" in out["reason"]


@needs_node
def test_a_new_gate_asks_first_then_starts():
    out = run_node(SETUP + """
let confirmed = false;
const client = fakeClient({ "/api/training/runs/qwen-1/gate": (path, options) => {
    if (options.method !== "POST") return VIEW;
    if (!options.body.confirm) {
      const e = new Error("confirm first: 24 prompts and 13 benchmark cases, about 9 min"); e.status = 428; throw e;
    }
    confirmed = true; return { job: { running: true, run: "qwen-1", done: 0, total: 122 } }; },
  "/api/training/gate/catalog": GATE_CATALOG });
const { openGate } = await import("__JS__/components/training_gate.js");
await openGate(client, { handle: "qwen-1" });
const dialog = layer.lastElementChild;
const setup = byClass(dialog, "gate-setup")[0];
named(dialog, "base_model").value = "base:1b"; named(dialog, "tuned_model").value = "tuned:1b";
named(dialog, "judge_model").value = "judge:8b"; named(dialog, "source").value = "eval";
named(dialog, "benchmark").value = "smoke"; named(dialog, "prompts").value = "24";
const labels = walk(dialog).filter((n) => n.className.includes("training-field-label")).map((n) => n.textContent);
const serve = buttonsNamed(dialog, "Serve the run through PyTorch").length;
buttonsNamed(dialog, "Start the gate")[0].click(); await tick(); await tick();
const asked = layer.lastElementChild.textContent;
const before = confirmed;
buttonsNamed(layer.lastElementChild, "Start").at(-1).click(); await tick(); await tick(); await tick();
const posts = client.calls.filter((c) => c.method === "POST").map((c) => c.body);
console.log(JSON.stringify({ open: setup.open, labels, serve, asked, before, confirmed, posts }));
""")
    assert out["open"] is True
    assert {"Base model to beat", "Tuned model", "Judge", "Prompts from", "Benchmark"} <= set(out["labels"])
    assert out["serve"] == 0                                    # the tuned model is already in the list
    assert "24 prompts and 13 benchmark cases" in out["asked"] and out["before"] is False and out["confirmed"] is True
    assert out["posts"][0] == {"base_model": "base:1b", "tuned_model": "tuned:1b", "judge_model": "judge:8b",
                               "source": "eval", "benchmark": "smoke", "prompts": 24}
    assert out["posts"][1]["confirm"] is True


@needs_node
def test_the_export_waits_for_the_verdict_unless_the_owner_insists():
    out = run_node(SETUP + """
const client = fakeClient({ "/api/training/runs/qwen-1/checkpoints": { checkpoints: [], export: {} },
  "/api/training/runs/qwen-1/export": (path, options) => ({ operation: "export", route: "adapter", name: "x",
                                                             ran: Boolean(options.body.run) }) });
const { openExport } = await import("__JS__/components/training_export.js");
let gateOpened = 0;
openExport(client, { handle: "qwen-1" }, { lock: { allowed: false, verdict: "not better", code: "no_gain" },
                                          onGate: () => { gateOpened += 1; } });
await tick(); await tick();
const dialog = layer.lastElementChild;
const run = buttonsNamed(dialog, "Run the export")[0];
const lockedText = text(byClass(dialog, "gate-lock")[0]);
const disabled = "disabled" in run.attrs;
buttonsNamed(dialog, "Export anyway…")[0].click(); await tick(); await tick();
buttonsNamed(layer.lastElementChild, "Export anyway").at(-1).click(); await tick(); await tick();
const enabled = !("disabled" in run.attrs);
run.click(); await tick(); await tick();
buttonsNamed(layer.lastElementChild, "Run").at(-1).click(); await tick(); await tick(); await tick();
const sent = client.calls.filter((c) => c.path.endsWith("/export")).map((c) => c.body);
openExport(client, { handle: "qwen-1" }, { lock: { allowed: true } });
const open = layer.lastElementChild;
console.log(JSON.stringify({ lockedText, disabled, enabled, sent, unlockedBox: byClass(open, "gate-lock").length,
  unlockedRun: "disabled" in buttonsNamed(open, "Run the export")[0].attrs }));
""")
    assert "Locked by the evaluation gate" in out["lockedText"] and "did not win more comparisons" in out["lockedText"]
    assert out["disabled"] is True and out["enabled"] is True
    assert "anyway" not in out["sent"][0] and out["sent"][-1]["anyway"] is True and out["sent"][-1]["confirm"] is True
    assert out["unlockedBox"] == 0 and out["unlockedRun"] is False


@needs_node
def test_a_finished_chat_model_run_shows_its_gate():
    out = run_node(SETUP + """
const { runRows } = await import("__JS__/components/training_runs.js");
const opened = [];
const act = { stop() {}, resume() {}, details() {}, useConfig() {}, logs() {}, charts() {}, exportRun() {},
              gate: (run) => opened.push(run.handle) };
const gates = { gates: { "qwen-1": { verdict: "better", status: "finished", win_rate: 0.75 } }, job: null };
const rows = runRows([{ handle: "qwen-1", status: "finished", checkpoints: [] },
  { handle: "voice-1", kind: "voice", status: "finished", checkpoints: [] },
  { handle: "qwen-2", status: "running", checkpoints: [] }], act, gates);
buttonsNamed(rows[0], "Evaluation gate")[0].click();
const before = runRows([{ handle: "a", status: "finished", checkpoints: [] }], { ...act, gate: undefined })
  .map((r) => buttonsNamed(r, "Evaluation gate").length);
console.log(JSON.stringify({ chip: byClass(rows[0], "gate-chip").map((n) => n.textContent),
  voice: buttonsNamed(rows[1], "Evaluation gate").length, running: buttonsNamed(rows[2], "Evaluation gate").length,
  opened, before }));
""")
    assert out["chip"] == ["✓ Better than the base · 75%"] and out["opened"] == ["qwen-1"]
    assert out["voice"] == 0 and out["running"] == 0 and out["before"] == [0]

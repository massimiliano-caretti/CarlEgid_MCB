"""
SKC-2: the Skill Creator's test bench (interface/js/components/skill_evals*.js) in node with the fake DOM and engine
client of test_artifacts_interface.py: nothing of it loads at start-up and its stylesheet loads only when it opens;
Run sends the chosen cases with the chat's model, the job bar follows the job and the finished runs open the review
(benchmark with the delta, outputs side by side, pictures through the token URL, every check with its evidence); the
owner's note is saved; the case form sends its checks with their keys; the trigger tab saves the requests before
measuring, and a new description is applied only after the confirmation (confirm: true sent then).
"""

from __future__ import annotations

from pathlib import Path

from tests.interface.test_artifacts_interface import needs_node, run_node

ROOT = Path(__file__).resolve().parents[2]
SETUP = r"""
const head = new FakeNode("head");
head.append = function (...nodes) { FakeNode.prototype.append.call(this, ...nodes); nodes.forEach((n) => n.dispatch("load")); };
document.head = head;
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const calls = (client, path, method) => client.calls.filter((c) => c.path.startsWith(path) && (!method || c.method === method));
const PATH = "/home/me/.claude/skills/csv-summary/SKILL.md";
const SKILL = { path: PATH, folder: "/home/me/.claude/skills/csv-summary", name: "csv-summary", description: "summarise CSV orders",
  trigger: "", source: "home", editable: true, error: "", base_hash: "h1", model_invocable: true, forked: false };
const CASE = { name: "sum-orders", prompt: "Summarise orders.csv", expected_outcome: "the total", source: "folder",
  graders: [{ type: "file_exists", path: "summary.md", statement: "writes summary.md" }], files: ["orders.csv"], errors: [], warnings: [] };
const OVERVIEW = { skill: SKILL, cases: [CASE, { ...CASE, name: "broken", errors: ["prompt.md: missing"] }], case_errors: [],
  iterations: [], queries: [{ query: "sum my orders.csv", should_trigger: true }], optimization: null, job: null,
  models: ["qwen3:8b", "tool-model"], default_model: "chat-model",
  settings: { repetitions: 1, max_repetitions: 5, rounds: 5 } };
const RAN = { ...OVERVIEW, iterations: [{ number: 1, ran: true, configs: ["with_skill", "without_skill"], pass_rates: { with_skill: 1, without_skill: 0.5 },
  delta: "+0.50", improved: false, has_draft: false }] };
const RUN = (passed, files) => ({ run: 1, folder: "with_skill", response: "done", timing: { total_duration_seconds: 2.5, total_tokens: 120, status: "finished" },
  grading: { expectations: [{ text: "writes summary.md", passed, evidence: passed ? "summary.md exists" : "no summary.md" }], summary: {} }, files });
const ITERATION = { iteration: 1, plan: {}, configs: ["with_skill", "without_skill"], skill_text: "---\nname: csv-summary\n---\n", previous_text: "",
  benchmark: { run_summary: { with_skill: { pass_rate: { mean: 1, stddev: 0 }, time_seconds: { mean: 2.5, stddev: 0.5 }, tokens: { mean: 120, stddev: 0 } },
    without_skill: { pass_rate: { mean: 0.5, stddev: 0 }, time_seconds: { mean: 2, stddev: 0 }, tokens: { mean: 90, stddev: 0 } },
    delta: { pass_rate: "+0.50", time_seconds: "+0.5", tokens: "+30" } }, notes: ["a note"] },
  benchmark_md: "", feedback: {}, improve: null,
  cases: [{ name: "sum-orders", prompt: "Summarise orders.csv", expected_outcome: "the total", graders: [], comparisons: [],
    runs: { with_skill: [RUN(true, [{ name: "summary.md", kind: "text", input: false, preview: "total 2" }, { name: "chart.png", kind: "image", input: false }])],
            without_skill: [{ ...RUN(false, []), folder: "without_skill" }] } }] };
"""


@needs_node
def test_run_follows_the_job_then_opens_the_review():
    out = run_node(SETUP + """
let polled = 0;
let overview = OVERVIEW;
const client = fakeClient({
  "/api/skill-evals/overview": () => overview,
  "/api/skill-evals/runs": { job: { kind: "runs", state: "running", done: 0, total: 2, waiting: "", current: "" } },
  "/api/skill-evals/job": () => {
    polled += 1;
    if (polled === 1) return { job: { kind: "runs", state: "running", done: 1, total: 2, waiting: "chat", current: "sum-orders" } };
    overview = RAN;
    return { job: { kind: "runs", state: "finished", done: 2, total: 2, waiting: "", result: { iteration: 1 } } };
  },
  "/api/skill-evals/iteration": ITERATION,
  "/api/skill-evals/feedback": (path, options) => ({ feedback: { [options.body.case]: options.body.text } }),
});
const before = head.children.length;
const { openSkillEvals } = await import("__JS__/components/skill_evals.js");
const afterImport = head.children.length;
const ctx = await openSkillEvals(client, { path: PATH, conversation_id: "c1" }, { pollMs: 5 });
const picks = walk(layer).filter((n) => n.tagName === "input" && n.attrs.type === "checkbox");
await buttonsNamed(layer, "Run")[0].click();
await wait(8);
const waiting = byClass(layer, "skill-evals-job-wait")[0].textContent;
await wait(60);
const text = layer.textContent;
const images = walk(layer).filter((n) => n.tagName === "img").map((n) => n.attrs.src);
const deltas = byClass(layer, "delta").map((n) => [n.textContent, n.className]);
const note = byClass(layer, "skill-evals-note")[0];
note.value = "flag the odd rows";
await buttonsNamed(layer, "Save the note")[0].click();
await tick();
console.log(JSON.stringify({ before, afterImport, styles: head.children.map((n) => n.attrs.href), tab: ctx.tab,
  disabled: picks.map((n) => "disabled" in n.attrs), runs: calls(client, "/api/skill-evals/runs").map((c) => c.body),
  overviewRef: calls(client, "/api/skill-evals/overview")[0].path, waiting, text, images, deltas,
  feedback: calls(client, "/api/skill-evals/feedback").map((c) => c.body) }));
process.exit(0);              // the toasts\' timers would keep node waiting
""")
    assert out["before"] == 0 and out["afterImport"] == 0 and out["styles"] == ["css/skill_evals.css"]
    assert out["overviewRef"] == "/api/skill-evals/overview?path=%2Fhome%2Fme%2F.claude%2Fskills%2Fcsv-summary%2FSKILL.md&conversation_id=c1"
    assert out["disabled"] == [False, True]                          # a case with errors is never run
    assert out["runs"] == [{"path": "/home/me/.claude/skills/csv-summary/SKILL.md", "conversation_id": "c1", "cases": ["sum-orders"],
                            "model": "chat-model", "repetitions": 1, "baseline": "without_skill"}]
    assert out["waiting"] == "Waiting: a chat goes first" and out["tab"] == "review"
    text = out["text"]
    assert "With the skill" in text and "Without the skill" in text and "100%" in text and "50%" in text
    assert "summary.md exists" in text and "no summary.md" in text and "total 2" in text and "a note" in text
    assert out["images"] == ["http://engine/api/skill-evals/file?path=%2Fhome%2Fme%2F.claude%2Fskills%2Fcsv-summary%2FSKILL.md"
                             "&conversation_id=c1&iteration=1&case=sum-orders&config=with_skill&run=with_skill&name=chart.png"
                             "?token=SESSION-SECRET"]
    assert ["+0.50", "delta better"] in out["deltas"] and ["+0.5", "delta worse"] in out["deltas"]
    assert out["feedback"] == [{"path": "/home/me/.claude/skills/csv-summary/SKILL.md", "conversation_id": "c1", "iteration": 1,
                                "case": "sum-orders", "text": "flag the odd rows"}]


@needs_node
def test_the_case_form_sends_its_checks_with_their_keys():
    out = run_node(SETUP + """
const client = fakeClient({ "/api/skill-evals/overview": OVERVIEW,
  "/api/skill-evals/case": (path, options) => ({ case: { ...CASE, name: options.body.case.name } }) });
const { openSkillEvals } = await import("__JS__/components/skill_evals.js");
await openSkillEvals(client, PATH, { pollMs: 5 });
buttonsNamed(layer, "New test case")[0].click();
await tick();
const form = byClass(layer, "skill-evals-form")[0];
const fields = walk(form).filter((n) => n.tagName === "input" || n.tagName === "textarea");
fields[0].value = "big-file";
fields[1].value = "Summarise big.csv";
const select = walk(form).find((n) => n.tagName === "select");
select.value = "contains";
await select.dispatch("change");
const grader = walk(form).filter((n) => n.tagName === "input").filter((n) => n.className !== "skill-evals-statement" && n !== fields[0]);
walk(form).find((n) => n.className === "skill-evals-statement").value = "mentions the total";
grader[0].value = "total";
await buttonsNamed(layer, "Save the case")[0].click();
await tick();
console.log(JSON.stringify({ sent: calls(client, "/api/skill-evals/case", "PUT").map((c) => c.body.case) }));
process.exit(0);              // the toasts\' timers would keep node waiting
""")
    assert out["sent"] == [{"name": "big-file", "prompt": "Summarise big.csv", "expected_outcome": "",
                            "graders": [{"type": "contains", "statement": "mentions the total", "text": "total"}], "files": []}]


@needs_node
def test_the_trigger_tab_saves_before_measuring_and_applies_after_the_confirmation():
    out = run_node(SETUP + """
const LOOP = { before: { round: 0, description: "summarise CSV orders", train_accuracy: 0.5, test_accuracy: 0.5, rows: [] },
  best: { round: 2, description: "summarise and check CSV order files", train_accuracy: 1, test_accuracy: 0.75, rows: [] }, improved: true,
  criterion: "listed", attempts: [{ round: 0, description: "summarise CSV orders", train_accuracy: 0.5, test_accuracy: 0.5 },
    { round: 2, description: "summarise and check CSV order files", train_accuracy: 1, test_accuracy: 0.75 }] };
const client = fakeClient({ "/api/skill-evals/overview": { ...OVERVIEW, optimization: LOOP },
  "/api/skill-evals/queries": (path, options) => ({ queries: options.body.queries }),
  "/api/skill-evals/triggers/measure": { description: "summarise CSV orders", passed: 1, total: 1, accuracy: 1, notes: ["no_embeddings"],
    rows: [{ query: "sum my orders.csv", should_trigger: true, triggered: true, pass: true, score: 0.81 }] },
  "/api/skill-evals/triggers/apply": { iteration: 1, skill: {} } });
const { openSkillEvals } = await import("__JS__/components/skill_evals.js");
const ctx = await openSkillEvals(client, PATH, { pollMs: 5 });
await ctx.show("triggers");
await buttonsNamed(layer, "Measure now")[0].click();
await tick(); await tick();
const measured = byClass(layer, "skill-evals-measure")[0].textContent;
const order = client.calls.filter((c) => c.method !== "GET").map((c) => c.path);
buttonsNamed(layer, "Apply the new description")[0].click();
await tick();
await buttonsNamed(layer, "Cancel").at(-1).click();
await tick();
const afterCancel = calls(client, "/api/skill-evals/triggers/apply").length;
buttonsNamed(layer, "Apply the new description")[0].click();
await tick();
await buttonsNamed(layer, "Apply").at(-1).click();
await tick(); await tick();
console.log(JSON.stringify({ measured, order, afterCancel, text: layer.textContent,
  applied: calls(client, "/api/skill-evals/triggers/apply").map((c) => c.body) }));
process.exit(0);              // the toasts\' timers would keep node waiting
""")
    assert out["order"] == ["/api/skill-evals/queries", "/api/skill-evals/triggers/measure"]
    assert "1 of 1 right (100%)" in out["measured"] and "similarity 0.81" in out["measured"]
    assert "The embedding model is not available now" in out["measured"]
    assert "Best: 75% on the held-out requests" in out["text"] and "Before: 50% on the held-out requests" in out["text"]
    assert out["afterCancel"] == 0
    assert out["applied"] == [{"path": "/home/me/.claude/skills/csv-summary/SKILL.md",
                               "description": "summarise and check CSV order files", "base_hash": "h1", "confirm": True}]


def test_nothing_of_the_test_bench_loads_at_start_up():
    import importlib.util

    spec = importlib.util.spec_from_file_location("serve_interface", ROOT / "interface" / "serve_interface.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    graph = server.module_graph(ROOT / "interface", "js/main.js")
    assert not [name for name in graph if "skill_evals" in name]
    assert "skill_evals.css" not in (ROOT / "interface" / "index.html").read_text(encoding="utf-8")

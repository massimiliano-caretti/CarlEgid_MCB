"""
PC-7.1: the projects on the agents board (interface/js/components/agents_map_projects.js) in node with the fake DOM
and engine client of test_artifacts_interface.py: a card per project with its progress and shared budget (a spent
share in red), the tasks in four lanes with role, files, what they used and their evidence; Stop on a running worker,
Reopen with a note on a blocked one, the integrated patch applied only after a confirmation that names the files;
the new-project form; an engine without the route hides the section; every string translated.
"""

from __future__ import annotations

import json
from pathlib import Path

from tests.interface.test_artifacts_interface import needs_node, run_node

ROOT = Path(__file__).resolve().parents[2]
SETUP = r"""
const head = new FakeNode("head");
head.append = function (...nodes) {
  FakeNode.prototype.append.call(this, ...nodes); nodes.forEach((n) => n.dispatch("load"));
};
document.head = head;
const text = (root) => walk(root).map((n) => n._text).join(" ");
const PROJECT = { id: "p1", title: "Fix the parser", status: "blocked", running: false, total: 4, note: "",
  conversation_id: "c9", counts: { done: 1, running: 1, blocked: 1, waiting: 1 },
  budget: { seconds: { used: 120, limit: 600 }, tokens: { used: 50000, limit: 50000 },
    attempts: { used: 3, limit: 0 } } };
const DETAIL = { ...PROJECT, folder: "/work/repo",
  decisions: [{ who: "planner", kind: "plan", text: "4 tasks", why: "first plan" }],
  integration: { status: "ready", file_count: 2, files: [{ path: "src/a.py" }, { path: "tests/test_a.py" }],
    base: { kind: "git", commit: "1a2b3c4d5e6f7a8b", local: ["app.py", "new.txt"], history: [{ why: "rebase" }] },
    conflicts: [], checks: { state: "verified", why: "3 passed on the combined change",
      runs: [{ what: "combined change", ran: true, passed: 3, failed: 0, errors: 0 }] } },
  tasks: [
    { id: "t1", title: "Explore", role: "explorer", status: "done", files: [],
      spent: { seconds: 40, tokens: 9000, attempts: 1 },
      result: { status: "done", evidence: [{ kind: "command", text: "rg parse" },
        { kind: "test", text: "pytest: 3 passed" }] } },
    { id: "t2", title: "Patch", role: "implementer", status: "running", files: ["src/a.py"], assignee: "coder · t2-1",
      spent: {}, result: null },
    { id: "t3", title: "Test", role: "tester", status: "blocked", files: ["tests/test_a.py"],
      note: "budget: tokens spent",
      spent: { attempts: 2 }, result: null },
    { id: "t4", title: "Review", role: "reviewer", status: "waiting", files: [], spent: {}, result: null } ] };
"""


def run(script: str) -> dict:
    return run_node(SETUP + script)


@needs_node
def test_a_project_card_shows_progress_budget_lanes_and_evidence():
    out = run("""
const { ProjectsPanel, laneOf, progressLine, budgetParts } = await import("__JS__/components/agents_map_projects.js");
const client = fakeClient({ "/api/projects/agents/p1": DETAIL, "/api/projects/agents": { projects: [PROJECT] } });
let changes = 0;
const panel = new ProjectsPanel(client, { onChange: () => { changes += 1; } });
await panel.load();
let section = panel.view();
const closed = { text: text(section), meters: byClass(section, "agp-meter").map((n) => n.className),
  lanes: byClass(section, "agp-lane").length };
await buttonsNamed(section, "Show the tasks")[0].click();
section = panel.view();
const lanes = byClass(section, "agp-lane").map((lane) => [lane.className.split(" ").at(-1),
  byClass(lane, "agp-task").map((n) => n.attrs["data-task"])]);
await byClass(section, "agp-evidence")[0].click();
section = panel.view();
console.log(JSON.stringify({ closed, lanes, changes, evidence: text(byClass(section, "agp-evidence-list")[0]),
  open: text(section), patch: byClass(section, "agp-patch")[0].className,
  helpers: [laneOf("failed"), laneOf("ready"), laneOf("odd"), progressLine(PROJECT),
    budgetParts({ seconds: { used: 1500, limit: 1000 } })[0]],
  calls: client.calls.map((c) => c.path) }));
""")
    closed = out["closed"]
    assert "Projects" in closed["text"] and "Fix the parser" in closed["text"] and closed["lanes"] == 0
    assert "1/4 done · 1 running · needs you: 1" in closed["text"]
    assert "120/600 s" in closed["text"] and "50k/50k tokens" in closed["text"] and "3 attempts" in closed["text"]
    assert closed["meters"] == ["agp-meter ok", "agp-meter spent", "agp-meter ok"]    # the spent share in red
    assert out["lanes"] == [["running", ["t2"]], ["blocked", ["t3"]], ["waiting", ["t4"]], ["done", ["t1"]]]
    assert out["changes"] >= 2
    assert "rg parse" in out["evidence"] and "pytest: 3 passed" in out["evidence"]
    opened = out["open"]
    assert "coder · t2-1" in opened and "src/a.py" in opened and "budget: tokens spent" in opened
    assert "2 attempts" in opened and "9k tokens" in opened and "explorer" in opened
    assert "2 file(s) ready: nothing reaches your folder before you apply" in opened
    assert "planner: " in opened and "first plan" in opened and out["patch"].endswith("ready")
    assert "Every worker starts from commit 1a2b3c4d5e · local changes included: app.py, new.txt · the base " \
           "changed 1 time(s): see the log" in opened                     # the fixed base (PC-8 A2)
    assert out["helpers"][:3] == ["blocked", "waiting", "waiting"]
    assert out["helpers"][3] == "1/4 done · 1 running · needs you: 1"
    assert out["helpers"][4]["spent"] and out["helpers"][4]["ratio"] == 1 and out["helpers"][4]["text"] == "1.5k/1k s"
    assert out["calls"] == ["/api/projects/agents", "/api/projects/agents/p1"]


@needs_node
def test_stop_reopen_and_apply_only_after_the_confirmation():
    out = run("""
const { ProjectsPanel } = await import("__JS__/components/agents_map_projects.js");
const client = fakeClient({ "/api/projects/agents/p1": DETAIL, "/api/projects/agents": { projects: [PROJECT] } });
const panel = new ProjectsPanel(client);
panel.expanded.add("p1");
await panel.load();
let section = panel.view();
await buttonsNamed(byClass(section, "agp-task").find((n) => n.attrs["data-task"] === "t2"), "Stop")[0].click();
section = panel.view();
const t3 = () => byClass(panel.view(), "agp-task").find((n) => n.attrs["data-task"] === "t3");
await buttonsNamed(t3(), "Reopen…")[0].click();
const form = byClass(t3(), "agp-reopen")[0];
byClass(form, "agp-input")[0].value = "use the smaller fixture";
const kept = byClass(t3(), "agp-input")[0].value;                // a new look keeps what is typed
await buttonsNamed(form, "Reopen")[0].click();
section = panel.view();
const applying = buttonsNamed(section, "Apply…")[0].click();
await tick();
const confirm = layer.lastElementChild;
const question = confirm.textContent;
await buttonsNamed(confirm, "Cancel")[0].click(); await applying;
const afterCancel = client.calls.filter((c) => c.path.endsWith("/apply")).length;
const again = buttonsNamed(panel.view(), "Apply…")[0].click();
await tick();
await buttonsNamed(layer.lastElementChild, "Apply").at(-1).click(); await again;
console.log(JSON.stringify({ question, afterCancel, kept,
  posts: client.calls.filter((c) => c.method === "POST").map((c) => [c.path, c.body]) }));
""")
    assert "/work/repo" in out["question"] and "src/a.py, tests/test_a.py" in out["question"]
    assert out["afterCancel"] == 0                                                   # nothing applied without the OK
    assert out["kept"] == "use the smaller fixture"
    assert out["posts"] == [["/api/projects/agents/p1/tasks/t2/stop", {}],
                            ["/api/projects/agents/p1/tasks/t3/reopen", {"note": "use the smaller fixture"}],
                            ["/api/projects/agents/p1/apply", {"confirm": True}]]


@needs_node
def test_an_unverified_patch_says_so_and_is_applied_only_as_unverified():
    out = run("""
const { ProjectsPanel } = await import("__JS__/components/agents_map_projects.js");
const { checksState, runLines } = await import("__JS__/components/agents_map_patch.js");
const unverified = { ...DETAIL, integration: { ...DETAIL.integration, checks: { state: "failed",
  why: "1 new failure(s) on the combined change", runs: [
    { what: "combined change", ran: true, passed: 2, failed: 1, errors: 0 },
    { what: "base", ran: true, passed: 3, failed: 0, errors: 0, timed_out: true }] } } };
const client = fakeClient({ "/api/projects/agents/p1": unverified, "/api/projects/agents": { projects: [PROJECT] } });
const panel = new ProjectsPanel(client);
panel.expanded.add("p1");
await panel.load();
const section = panel.view();
const shown = text(section);
const plain = buttonsNamed(section, "Apply…").length;
const applying = buttonsNamed(section, "Apply unverified…")[0].click();
await tick();
const question = layer.lastElementChild.textContent;
await buttonsNamed(layer.lastElementChild, "Apply unverified").at(-1).click(); await applying;
await buttonsNamed(panel.view(), "Run the checks again")[0].click();
console.log(JSON.stringify({ shown, plain, question, checks: byClass(section, "agp-checks")[0].className,
  states: [checksState({}), checksState({ checks: { state: "odd" } }), checksState({ checks: { state: "partial" } })],
  lines: runLines(unverified.integration),
  posts: client.calls.filter((c) => c.method === "POST").map((c) => [c.path, c.body]) }));
""")
    assert "Not verified: a test fails on this combination that passes without it" in out["shown"]
    assert "1 new failure(s)" in out["shown"] and out["plain"] == 0
    assert "Not verified" in out["question"] and "src/a.py, tests/test_a.py" in out["question"]
    assert out["checks"].endswith("failed")
    assert out["states"] == ["unverified", "unverified", "partial"]
    assert out["lines"] == ["combined change: 2 passed, 1 failing", "base: 3 passed, 0 failing timed out"]
    assert out["posts"] == [["/api/projects/agents/p1/apply", {"confirm": True, "unverified": True}],
                            ["/api/projects/agents/p1/checks", {}]]


@needs_node
def test_the_new_project_form_and_an_engine_without_the_route():
    out = run("""
const { ProjectsPanel } = await import("__JS__/components/agents_map_projects.js");
const client = fakeClient({ "/api/projects/agents": (path, options) => (options.method === "POST"
  ? { ...DETAIL, id: "p2", title: "New" } : { projects: [] }) });
const panel = new ProjectsPanel(client);
await panel.load();
let section = panel.view();
const empty = text(section);
await buttonsNamed(section, "New project")[0].click();
section = panel.view();
const form = byClass(section, "agp-form")[0];
const [goal, folder] = byClass(form, "agp-input");
goal.value = "  Add a CSV export  "; folder.value = "/work/repo";
const boxes = walk(form).filter((n) => n.tagName === "input" && n.attrs.type === "checkbox");
boxes[0].checked = true; boxes[1].checked = false;
await form.dispatch("submit"); await tick(); await tick();
const missing = { request() {
  const error = new Error("Not Found"); error.status = 404; return Promise.reject(error);
} };
const old = new ProjectsPanel(missing);
await old.load();
console.log(JSON.stringify({ empty, creating: panel.creating, expanded: [...panel.expanded],
  post: client.calls.find((c) => c.method === "POST"), hidden: old.view() === null }));
""")
    assert "No project yet" in out["empty"]
    assert out["post"]["body"] == {"goal": "Add a CSV export", "folder": "/work/repo", "run": False,
                                   "permissions": {"mode": "read_only"}}
    assert out["creating"] is False and out["expanded"] == ["p2"]
    assert out["hidden"] is True


@needs_node
def test_waiting_time_apart_and_rebase_and_retry_on_a_clash():
    out = run("""
const { ProjectsPanel, waitingText, rebaseTargets } = await import("__JS__/components/agents_map_projects.js");
const clash = { ...DETAIL, waiting_s: 42, integration: { status: "conflict", file_count: 0, files: [],
  conflicts: ["src/a.py: t2 and t4 both changed it"],
  clashes: [{ path: "src/a.py", earlier: "t2", later: "t4" }, { path: "src/b.py", earlier: "t2", later: "t4" }] },
  tasks: DETAIL.tasks.map((task) => task.id === "t1" ? { ...task, spent: { ...task.spent, waiting: 7 } } : task) };
const client = fakeClient({ "/api/projects/agents/p1": clash,
  "/api/projects/agents": { projects: [{ ...PROJECT, waiting_s: 42 }] } });
const panel = new ProjectsPanel(client);
panel.expanded.add("p1");
await panel.load();
const section = panel.view();
const buttons = buttonsNamed(section, "Rebase and retry t4");
await buttons[0].click();
console.log(JSON.stringify({ shown: text(section), buttons: buttons.length,
  helpers: [waitingText(0), waitingText(41.6), rebaseTargets({}), rebaseTargets(clash.integration)],
  posts: client.calls.filter((c) => c.method === "POST").map((c) => c.path) }));
""")
    assert "waited 42 s for the model (not counted)" in out["shown"]
    assert "waited 7 s for the model (not counted)" in out["shown"]                       # per task too
    assert out["buttons"] == 1                                                            # once per later task
    assert out["helpers"] == ["", "waited 42 s for the model (not counted)", [], ["t4"]]
    assert out["posts"] == ["/api/projects/agents/p1/tasks/t4/rebase"]


@needs_node
def test_the_card_says_what_the_evidence_supports():
    out = run("""
const { ProjectsPanel, outcomeLine } = await import("__JS__/components/agents_map_projects.js");
const plausible = { ...PROJECT, status: "done", outcome: { level: "plausible_fix", label: "plausible fix",
  why: "3 passed; nothing reproduced the problem first", evidence: ["combined change: 3 passed, 0 failing"] } };
const client = fakeClient({ "/api/projects/agents": { projects: [plausible] } });
const panel = new ProjectsPanel(client);
await panel.load();
const shown = byClass(panel.view(), "agp-outcome")[0];
console.log(JSON.stringify({ text: shown._text, cls: shown.className, title: shown.attrs.title,
  lines: [outcomeLine({}), outcomeLine({ outcome: { level: "reproduced_fixed", why: "" } }),
    outcomeLine({ outcome: { level: "checks_missing", why: "no test ran" } })] }));
""")
    assert out["text"] == "Plausible fix (not reproduced first): 3 passed; nothing reproduced the problem first"
    assert out["cls"].endswith("plausible_fix") and "combined change: 3 passed, 0 failing" in out["title"]
    assert out["lines"] == ["", "Reproduced and fixed", "Checks missing (nothing proven): no test ran"]


@needs_node
def test_checks_that_no_longer_hold_name_the_files_and_what_to_run_again():
    out = run("""
const { ProjectsPanel } = await import("__JS__/components/agents_map_projects.js");
const edited = { ...DETAIL, proof: { state: "stale", why: "files changed in the folder after the checks ran on them",
  changed: ["src/a.py"], rerun: ["combined change (pytest -q)"] } };
const client = fakeClient({ "/api/projects/agents/p1": edited, "/api/projects/agents": { projects: [PROJECT] } });
const panel = new ProjectsPanel(client);
panel.expanded.add("p1");
await panel.load();
const section = panel.view();
console.log(JSON.stringify({ stale: text(byClass(section, "agp-stale")[0]),
  rerun: text(byClass(section, "agp-rerun")[0]) }));
""")
    assert out["stale"] == "The checks no longer hold: files changed in the folder after the checks ran on them; src/a.py"
    assert out["rerun"].strip() == "Run again: combined change (pytest -q)"


def test_the_projects_strings_are_translated_and_typed():
    from scripts.i18n.extract_i18n import LANGUAGES, collect_keys, page_of
    keys = collect_keys()
    own = {key for key, files in keys.items() if any("agents_map_projects" in name for name in files)}
    assert len(own) > 30
    for code in LANGUAGES:
        catalogs = {page: json.loads((ROOT / "interface" / "i18n" / (f"pages/{page}/" if page else "") / f"{code}.json")
                                     .read_text(encoding="utf-8")) for page in ("", "agents_map")}
        for key in own:
            assert catalogs[page_of(set(keys[key]))].get(key, "").strip(), (code, key)
    config = json.loads((ROOT / "interface" / "jsconfig.json").read_text(encoding="utf-8"))
    assert "js/components/agents_map_projects.js" in config["include"]

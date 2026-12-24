"""
components/tool_step.js: a tool step is one row on the turn's line of dots: the dot's state, what the step does, the
output's lines and the duration, the outcome badge and the error line of a failed step; its detail is built only when
it is opened (a small edit opens by itself); a running live step's duration ticks.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.interface.test_review_interface import needs_node  # noqa: E402
from tests.interface.test_ui_coderender_interface import TURN, run_dom  # noqa: E402

ROW = TURN + """
const row = (id) => { const s = view.toolSteps.get(id); const summary = s.details.children[0];
  const text = (name) => byClass(summary, name)[0];
  return { cls: [...s.details._cls].filter((c) => c !== "tool-step").sort(), title: text("tool-title")?.textContent,
    meta: text("tool-meta")?.textContent, badge: text("tool-badge")?.hidden ? null : text("tool-badge")?.textContent,
    error: text("tool-error-line")?.hidden ? null : text("tool-error-line")?.textContent, open: Boolean(s.details.open),
    rows: byClass(s.details, "cv-row").length, built: s.built }; };
"""


@needs_node
def test_a_failed_test_run_is_red_with_its_badge_lines_and_error():
    out = run_dom(ROW + r"""
view.addToolCall({ call_id: "t", name: "run_shell", arguments: { command: "uv run pytest -q tests/unit/a/test_x.py" },
  startedAt: "2026-12-24T08:00:00Z" });
const before = row("t");
view.setToolResult({ call_id: "t", ok: false, finishedAt: "2026-12-24T08:00:32Z",
  output: "Exit code: 1\n--- output ---\nTraceback (most recent call last):\nAssertionError\n1 failed, 10 passed in 3.1s\n" });
console.log(JSON.stringify({ before, after: row("t"), turn: [...view.root._cls].includes("has-steps") }));
""")
    before, after = out["before"], out["after"]
    assert before["cls"] == ["running"] and before["title"] == "Run the tests in tests/unit/a/test_x.py"
    assert before["built"] is False and before["rows"] == 0          # nothing drawn until it is opened
    assert after["cls"] == ["failed"] and after["badge"] == "Tests failed"
    assert after["meta"] == "3 lines · 32 s" and after["error"] == "AssertionError"
    assert out["turn"] is True


@needs_node
def test_a_passing_step_is_green_and_an_unknown_command_keeps_the_tool_label():
    out = run_dom(ROW + r"""
view.addToolCall({ call_id: "ok", name: "run_tests", arguments: {}, startedAt: 1000 });
view.setToolResult({ call_id: "ok", ok: true, finishedAt: 3400, output: "Tests (pytest): ALL PASSED - 28 passed, 0 failed, 0 errors, 0 skipped" });
view.addToolCall({ call_id: "x", name: "run_shell", arguments: { command: "frobnicate --all" }, startedAt: 0 });
view.setToolResult({ call_id: "x", ok: true, finishedAt: 0, output: "Exit code: 0\n--- output ---\n" });
console.log(JSON.stringify({ ok: row("ok"), x: row("x") }));
""")
    assert out["ok"]["cls"] == ["ok"] and out["ok"]["badge"] == "28 tests passed" and out["ok"]["meta"] == "1 line · 2 s"
    assert out["ok"]["title"] == "Run the tests" and out["ok"]["error"] is None
    assert out["x"]["title"] == "Running a shell command" and out["x"]["meta"] == "No output"          # stored times: no sub-second duration


@needs_node
def test_the_detail_is_built_once_when_opened_and_keeps_the_result():
    out = run_dom(ROW + r"""
view.addToolCall({ call_id: "r", name: "read_file", arguments: { path: "src/a.py" } });
view.setToolResult({ call_id: "r", ok: true, output: "line 1\nline 2" });
const s = view.toolSteps.get("r");
const closed = row("r");
s.details.open = true; s.details.dispatchEvent({ type: "toggle" });
s.details.dispatchEvent({ type: "toggle" });
console.log(JSON.stringify({ closed, built: s.built, details: byClass(s.details, "tool-detail").length,
  output: byClass(s.details, "tool-output")[0].textContent }));
""")
    assert out["closed"]["built"] is False and out["closed"]["title"] == "Read a.py"
    assert out["built"] is True and out["details"] == 1 and out["output"] == "line 1\nline 2"


@needs_node
def test_a_long_command_folds_after_three_lines():
    out = run_dom(ROW + r"""
const command = Array.from({ length: 10 }, (_, i) => `echo ${i}`).join("\n");
view.addToolCall({ call_id: "c", name: "run_shell", arguments: { command } });
const s = view.toolSteps.get("c"); s.build();
const more = byClass(s.details, "code-view-more")[0];
console.log(JSON.stringify({ rows: byClass(s.details, "cv-row").length, more: more.hidden ? null : more.textContent }));
""")
    assert out == {"rows": 3, "more": "Show all 10 lines"}


@needs_node
def test_a_live_step_ticks_and_stops_when_done():
    out = run_dom(ROW + r"""
const realNow = Date.now; let now = 50_000; Date.now = () => now;
const timers = []; globalThis.setInterval = (fn) => { timers.push(fn); return timers.length; }; globalThis.clearInterval = () => { timers.length = 0; };
view.addToolCall({ call_id: "l", name: "run_shell", arguments: { command: "sleep 5" }, live: true });
now += 4200; timers.forEach((fn) => fn());
const ticking = row("l").meta;
now += 1000; view.setToolResult({ call_id: "l", ok: true, output: "Exit code: 0\n--- output ---\ndone" });
timers.forEach((fn) => fn());
Date.now = realNow;
console.log(JSON.stringify({ ticking, done: row("l").meta, left: timers.length }));
""")
    assert out["ticking"] == "4 s" and out["done"] == "1 line · 5 s" and out["left"] == 0


@needs_node
def test_an_older_turn_works_its_rows_out_when_near_the_view():
    out = run_dom(ROW + r"""
const queued = []; view.later = (element, work) => queued.push(work);
view.addToolCall({ call_id: "h", name: "read_file", arguments: { path: "src/a.py" } });
view.setToolResult({ call_id: "h", ok: true, output: "a\nb" });
const before = row("h");
queued.forEach((work) => work());
console.log(JSON.stringify({ before, after: row("h"), queued: queued.length }));
""")
    assert out["queued"] == 2
    assert out["before"]["title"] == "Reading a file" and out["before"]["meta"] == "" and out["before"]["cls"] == ["ok"]
    assert out["after"]["title"] == "Read a.py" and out["after"]["meta"] == "2 lines"


GROUP = ROW + r"""
const groups = () => view.root.querySelectorAll("details.tool-group").map((g) => ({
  title: byClass(g.children[0], "tool-title")[0].textContent, cls: [...g._cls].filter((c) => !["tool-step", "tool-group"].includes(c)),
  steps: byClass(g, "tool-group-steps")[0].children.length }));
const read = (id, path) => view.addToolCall({ call_id: id, name: "read_file", arguments: { path } });
"""


@needs_node
def test_three_reading_steps_in_a_row_fold_into_one_row_and_a_failure_turns_it_red():
    out = run_dom(GROUP + r"""
read("a", "a.py"); read("b", "b.py");
const two = groups().length;                                    // two reads stay two rows
read("c", "c.py");
view.addToolCall({ call_id: "s", name: "search_code", arguments: { query: "x" } });
read("d", "d.py");
const live = groups();
["a", "b", "c", "s"].forEach((id) => view.setToolResult({ call_id: id, ok: true, output: "x" }));
view.setToolResult({ call_id: "d", ok: false, output: "Error: not found" });
console.log(JSON.stringify({ two, live, done: groups() }));
""")
    assert out["two"] == 0
    assert out["live"] == [{"title": "Read 4 files · 1 search", "cls": ["running"], "steps": 5}]
    assert out["done"][0]["cls"] == ["failed"]


@needs_node
def test_another_step_ends_the_run_of_reading_steps():
    out = run_dom(GROUP + r"""
read("a", "a.py"); read("b", "b.py");
view.addToolCall({ call_id: "e", name: "edit_file", arguments: { path: "a.py", old_text: "1", new_text: "2" } });
read("c", "c.py"); read("d", "d.py"); read("f", "f.py");
view.addToolCall({ call_id: "l", name: "list_directory", arguments: { path: "." } });
console.log(JSON.stringify({ groups: groups() }));
""")
    assert out["groups"] == [{"title": "Read 3 files · Listed 1 folder", "cls": ["running"], "steps": 4}]


@needs_node
def test_expand_all_opens_every_step_and_collapse_all_closes_them():
    out = run_dom(ROW + r"""
const { stepsToggleButton } = await import("__JS__/components/tool_step.js");
view.addToolCall({ call_id: "one", name: "run_shell", arguments: { command: "ls" } });
const alone = stepsToggleButton(view.body);
view.addToolCall({ call_id: "two", name: "run_shell", arguments: { command: "pwd" } });
const button = stepsToggleButton(view.body);
const opened = () => view.root.querySelectorAll("details.tool-step").map((d) => Boolean(d.open));
button.click(); const open = { all: opened(), title: button.title };
button.click();
console.log(JSON.stringify({ alone, open, closed: opened(), title: button.title }));
""")
    assert out["alone"] is None
    assert out["open"] == {"all": [True, True], "title": "Collapse all"}
    assert out["closed"] == [False, False] and out["title"] == "Expand all"


MOVED = ("Running in the background as bg-a1b2c3 (PID 4242): a long-lived command, still running after 10 s.\n"
         "Log: /w/logs/bg-a1b2c3.log\nRead it: shell_session action=logs name=bg-a1b2c3\n--- output so far ---\n"
         "  VITE ready\n  Local: http://localhost:5173/")


@needs_node
def test_a_command_in_the_background_ticks_blue_then_turns_green_or_red():
    out = run_dom(ROW + r"""
const realNow = Date.now; let now = Date.parse("2026-12-24T08:00:00Z"); Date.now = () => now;
const timers = []; globalThis.setInterval = (fn) => { timers.push(fn); return timers.length; }; globalThis.clearInterval = () => { timers.length = 0; };
for (const id of ["a", "b"]) view.addToolCall({ call_id: id, name: "run_shell", arguments: { command: "npm run dev" }, live: true });
now += 10_000;
for (const id of ["a", "b"]) view.setToolResult({ call_id: id, ok: true, output: __MOVED__ });
now += 120_000; timers.forEach((fn) => fn());
const moved = row("a");
view.toolSteps.get("a").setBackgroundTask({ status: "exited", exit_code: 0, ended_at: "2026-12-24T08:02:30Z" });
view.toolSteps.get("b").setBackgroundTask({ status: "failed", exit_code: 2, ended_at: "2026-12-24T08:01:00Z" });
timers.forEach((fn) => fn());
Date.now = realNow;
console.log(JSON.stringify({ moved, exited: row("a"), failed: row("b"), left: timers.length }));
""".replace("__MOVED__", json.dumps(MOVED)))
    assert out["moved"]["cls"] == ["background"] and out["moved"]["meta"] == "6 lines · running in background · 2 min 10 s"
    assert out["exited"]["cls"] == ["ok"] and out["exited"]["meta"] == "6 lines · ran in the background · 2 min 30 s"
    assert out["failed"]["cls"] == ["failed"] and out["failed"]["badge"] == "Exit code 2"
    assert out["failed"]["meta"] == "6 lines · ran in the background · 1 min 00 s" and out["left"] == 0


@needs_node
def test_a_redrawn_background_step_waits_for_its_task_and_a_lost_one_has_ended():
    out = run_dom(ROW + r"""
view.addToolCall({ call_id: "h", name: "run_shell", arguments: { command: "tail -f app.log" }, startedAt: "2026-12-24T08:00:00Z" });
view.setToolResult({ call_id: "h", ok: true, output: __MOVED__, finishedAt: "2026-12-24T08:00:10Z" });
const before = row("h");
view.toolSteps.get("h").setBackgroundTask(null);
console.log(JSON.stringify({ before, after: row("h") }));
""".replace("__MOVED__", json.dumps(MOVED)))
    assert out["before"]["cls"] == ["background"] and out["before"]["meta"] == "6 lines · in the background"
    assert out["after"]["cls"] == ["ok"] and out["after"]["meta"] == "6 lines · ran in the background · 10 s"


@needs_node
def test_the_background_steps_of_a_chat_share_one_request_until_they_end():
    out = run_dom(r"""
const { watchBackgroundStep } = await import("__JS__/components/background_steps.js");
const pending = []; globalThis.setTimeout = (fn) => { pending.push(fn); return pending.length; };
const asked = []; let status = "running";
const client = { request: async (path) => { asked.push(path); return { tasks: [{ label: "bg-1", status, exit_code: 0 }] }; } };
const seen = [];
const step = (name) => ({ details: { isConnected: true }, background: { name, status: "running" },
  setBackgroundTask(task) { seen.push([name, task?.status ?? null]); this.background.status = task?.status || "gone"; } });
watchBackgroundStep(step("bg-1"), client, "c9"); watchBackgroundStep(step("bg-2"), client, "c9");
const run = async () => { const fn = pending.shift(); await fn(); };
await run();
const first = { asked: asked.length, timers: pending.length };
status = "exited"; await run();
console.log(JSON.stringify({ first, seen, asked, timers: pending.length }));
""")
    assert out["first"] == {"asked": 1, "timers": 1}
    assert out["seen"] == [["bg-1", "running"], ["bg-2", None], ["bg-1", "exited"]]
    assert out["asked"] == ["/api/chat/c9/background-tasks"] * 2 and out["timers"] == 0

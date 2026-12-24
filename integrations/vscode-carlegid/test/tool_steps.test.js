"use strict";

// The tool steps of an answer as a work log (media/chat_steps.js, as the browser's components/tool_step.js): the dot's
// state, what the step does (lib/tool_step_text.js, shared byte-identical with the browser), the badge, the output's
// lines and the duration, the error line; the detail built only when opened; three or more reading steps folded into
// one group row; Expand all / Collapse all; the activity line's thinking tokens and playful word.

const test = require("node:test");
const assert = require("node:assert/strict");
const { loadWebview } = require("./support_webview");
const S = require("../lib/tool_step_text");

const FAILED_RUN = "Exit code: 1\n--- output ---\nTraceback (most recent call last):\nAssertionError\n1 failed, 10 passed in 3.1s\n";

function rowsOf(log) {
  return log.querySelectorAll("tool").filter((row) => row.step);
}

function view(row) {
  const by = (name) => row.querySelectorAll(name).find((node) => node.parentNode === row.children[0].children[0]
    || node.parentNode === row.children[0]) || null;
  const badge = by("tool-badge");
  const error = by("tool-error");
  const arg = by("arg");
  return {
    state: ["running", "done", "failed"].filter((name) => row.classList.contains(name)),
    title: by("verb").textContent, arg: arg ? arg.textContent : null, meta: by("tool-meta").textContent,
    badge: badge.hidden ? null : badge.textContent, tone: badge.hidden ? null : badge.className,
    error: error.hidden ? null : error.textContent, built: row.step.built, io: Boolean(row.io),
  };
}

function live() {
  const page = loadWebview({ tools: true });
  page.post({ type: "user", text: "fix the tests" });
  const event = (data) => page.post({ type: "event", event: data });
  return { ...page, event };
}

test("a live failed test run: running, then red with its badge, lines, duration and error line; nothing built", () => {
  const page = live();
  page.event({ type: "tool_call", call_id: "t", name: "run_shell", arguments: { command: "uv run pytest -q tests/unit/a/test_x.py" } });
  const [row] = rowsOf(page.log);
  const before = view(row);
  assert.deepEqual(before.state, ["running"]);
  assert.equal(before.title, "Run the tests in tests/unit/a/test_x.py");
  assert.equal(before.arg, "uv run pytest -q tests/unit/a/test_x.py");        // the command, beside what it does
  assert.match(before.meta, /^\d\.\d s$/);                                     // live: the duration from the start
  assert.equal(before.built, false);
  row.step.started -= 32000;                                                   // it ran 32 s
  page.event({ type: "tool_result", call_id: "t", name: "run_shell", ok: false, output: FAILED_RUN });
  const after = view(row);
  assert.deepEqual(after.state, ["failed"]);
  assert.equal(after.badge, "Tests failed");
  assert.equal(after.tone, "tool-badge danger");
  assert.equal(after.meta, "3 lines · 32 s");
  assert.equal(after.error, "AssertionError");
  assert.equal(after.built, false);
  assert.equal(after.io, false);                                               // P: no IN / OUT box until opened
});

test("tests that fail in a command that exited 0 still make the step red", () => {
  const page = live();
  page.event({ type: "tool_call", call_id: "t", name: "run_shell", arguments: { command: "pytest" } });
  page.event({ type: "tool_result", call_id: "t", name: "run_shell", ok: true, output: "E   AssertionError: 2 != 3\n1 failed in 0.2s\n" });
  const out = view(rowsOf(page.log)[0]);
  assert.deepEqual(out.state, ["failed"]);
  assert.equal(out.badge, "Tests failed");
  assert.equal(out.error, "AssertionError: 2 != 3");
});

test("a stored chat: durations from the saved times, a passing run green, an unknown command keeps its verb", () => {
  const page = loadWebview({ tools: true });
  page.post({ type: "history", title: "t", messages: [
    { id: "u", role: "user", content: "run them", created_at: "2026-12-24T08:00:00Z" },
    { id: "a", role: "assistant", content: "", created_at: "2026-12-24T08:00:00Z", tool_calls: [
      { id: "ok", name: "run_tests", arguments: {} }, { id: "x", name: "run_shell", arguments: { command: "frobnicate --all" } }] },
    { id: "r1", role: "tool", tool_call_id: "ok", created_at: "2026-12-24T08:00:32Z",
      content: "Tests (pytest): ALL PASSED - 28 passed, 0 failed, 0 errors, 0 skipped" },
    { id: "r2", role: "tool", tool_call_id: "x", created_at: "2026-12-24T08:00:00Z", content: "Exit code: 0\n--- output ---\n" },
  ] });
  const [ok, other] = rowsOf(page.log).map(view);
  assert.deepEqual(ok.state, ["done"]);
  assert.equal(ok.title, "Run the tests");
  assert.equal(ok.badge, "28 tests passed");
  assert.equal(ok.tone, "tool-badge ok");
  assert.equal(ok.meta, "1 line · 32 s");
  assert.equal(other.title, "Bash");                                           // no phrase for it: the tool's verb
  assert.equal(other.arg, "frobnicate --all");
  assert.equal(other.meta, "No output");                                       // stored times: no sub-second duration
  assert.equal(other.badge, null);
});

test("the detail is built once, when the step is first opened, with the result already known", () => {
  const page = live();
  page.event({ type: "tool_call", call_id: "s", name: "run_shell", arguments: { command: "ls -la" } });
  page.event({ type: "tool_result", call_id: "s", name: "run_shell", ok: true, output: "a\nb\n" });
  const [row] = rowsOf(page.log);
  assert.equal(row.step.built, false);
  row.open = true;
  row.listeners.toggle.forEach((handler) => handler());
  row.listeners.toggle.forEach((handler) => handler());                        // a second toggle builds nothing more
  assert.equal(row.step.built, true);
  const lines = row.io.children.map((line) => line.children[0].textContent);
  assert.deepEqual(lines, ["IN", "OUT"]);
  assert.equal(row.io.children[1].children[1].textContent, "a\nb");
  assert.equal(row.querySelectorAll("io").length, 1);
});

test("a row opened while it runs gets its OUT line when the result arrives", () => {
  const page = live();
  page.event({ type: "tool_call", call_id: "s", name: "run_shell", arguments: { command: "make" } });
  const [row] = rowsOf(page.log);
  row.open = true;
  row.listeners.toggle.forEach((handler) => handler());
  assert.deepEqual(row.io.children.map((line) => line.children[0].textContent), ["IN"]);
  page.event({ type: "tool_result", call_id: "s", name: "run_shell", ok: true, output: "built\n" });
  assert.deepEqual(row.io.children.map((line) => line.children[0].textContent), ["IN", "OUT"]);
});

test("three or more reading steps in a row fold into one group row; anything else ends the run", () => {
  const page = live();
  const call = (id, name, args) => {
    page.event({ type: "tool_call", call_id: id, name, arguments: args });
    page.event({ type: "tool_result", call_id: id, name, ok: true, output: "x" });
  };
  call("1", "read_file", { path: "a.py" });
  call("2", "read_file", { path: "b.py" });
  assert.equal(page.log.querySelectorAll("tool-group").length, 0);             // two: no group yet
  call("3", "search_code", { query: "add" });
  call("4", "read_file", { path: "c.py" });
  const [group] = page.log.querySelectorAll("tool-group");
  assert.equal(group.titleNode.textContent, "Read 3 files · 1 search");
  assert.equal(group.stepsBox.children.length, 4);
  assert.ok(group.classList.contains("done") && !group.open);
  call("5", "run_shell", { command: "pytest" });                              // another step ends the run
  page.event({ type: "token", text: "Now I read again." });                  // and so does text
  call("6", "read_file", { path: "d.py" });
  call("7", "read_file", { path: "e.py" });
  call("8", "read_file", { path: "f.py" });
  const groups = page.log.querySelectorAll("tool-group");
  assert.equal(groups.length, 2);
  assert.equal(groups[1].titleNode.textContent, "Read 3 files");
  const body = page.log.querySelector("turn-body");
  assert.deepEqual(body.children.filter((node) => node.classList.contains("tool")).map((node) => node.classList.contains("tool-group")),
    [true, false, true]);
});

test("a group's dot follows its steps: running while one runs, red when one failed", () => {
  const page = live();
  for (const id of ["1", "2"]) {
    page.event({ type: "tool_call", call_id: id, name: "read_file", arguments: { path: `${id}.py` } });
    page.event({ type: "tool_result", call_id: id, name: "read_file", ok: true, output: "x" });
  }
  page.event({ type: "tool_call", call_id: "3", name: "list_directory", arguments: { path: "src" } });
  const [group] = page.log.querySelectorAll("tool-group");
  assert.ok(group.classList.contains("running"));
  assert.equal(group.titleNode.textContent, "Read 2 files · Listed 1 folder");
  page.event({ type: "tool_result", call_id: "3", name: "list_directory", ok: false, output: "ERROR: no such folder" });
  assert.ok(group.classList.contains("failed") && !group.classList.contains("running"));
});

test("Expand all / Collapse all under an answer with two or more steps opens and closes every step", () => {
  const page = live();
  page.event({ type: "tool_call", call_id: "1", name: "run_shell", arguments: { command: "ls" } });
  page.event({ type: "tool_result", call_id: "1", name: "run_shell", ok: true, output: "a" });
  page.event({ type: "tool_call", call_id: "2", name: "run_shell", arguments: { command: "pwd" } });
  page.post({ type: "turnEnd" });
  const [button] = page.log.querySelectorAll("steps-toggle");
  assert.equal(button.title, "Expand all");
  button.click();
  const rows = rowsOf(page.log);
  assert.deepEqual(rows.map((row) => row.open), [true, true]);
  assert.equal(button.title, "Collapse all");
  button.click();
  assert.deepEqual(rows.map((row) => row.open), [false, false]);
  assert.equal(rows[1].classList.contains("running"), false);                 // the stopped step stops blinking
  // one step only: no button
  page.post({ type: "user", text: "again" });
  page.event({ type: "tool_call", call_id: "3", name: "run_shell", arguments: { command: "ls" } });
  page.post({ type: "turnEnd" });
  assert.equal(page.log.querySelectorAll("steps-toggle").length, 1);
});

test("a stored chat gets the button on every turn with two or more steps", () => {
  const page = loadWebview({ tools: true });
  const turn = (n, calls) => [{ id: `u${n}`, role: "user", content: "go" },
    { id: `a${n}`, role: "assistant", content: "", tool_calls: calls.map((id) => ({ id, name: "run_shell", arguments: { command: "ls" } })) }];
  page.post({ type: "history", title: "t", messages: [...turn(1, ["a", "b"]), ...turn(2, ["c"]), ...turn(3, ["d", "e", "f"])] });
  const turns = page.log.querySelectorAll("assistant");
  assert.deepEqual(turns.map((root) => root.querySelectorAll("steps-toggle").length), [1, 0, 1]);
});

test("one shared clock ticks the running steps and stops when none is left", () => {
  const page = live();
  page.event({ type: "tool_call", call_id: "1", name: "run_shell", arguments: { command: "sleep 9" } });
  page.event({ type: "tool_call", call_id: "2", name: "run_shell", arguments: { command: "sleep 8" } });
  const clocks = page.intervals.filter((timer) => timer.handler === page.context.tickSteps);
  assert.equal(clocks.length, 1);                                              // one clock for both
  const [first] = rowsOf(page.log);
  first.step.started -= 5000;
  clocks[0].handler();
  assert.equal(view(first).meta, "5 s");
  page.event({ type: "tool_result", call_id: "1", name: "run_shell", ok: true, output: "" });
  page.event({ type: "tool_result", call_id: "2", name: "run_shell", ok: true, output: "" });
  clocks[0].handler();
  assert.equal(clocks[0].cleared, true);
});

test("the row's texts are translated with the panel's table", () => {
  const strings = { "Run the tests in {target}": "Esegue i test in {target}", "Tests failed": "Test falliti", "{count} lines": "{count} righe" };
  const page = loadWebview({ tools: true, strings });
  page.post({ type: "user", text: "x" });
  page.post({ type: "event", event: { type: "tool_call", call_id: "t", name: "run_tests", arguments: { target: "tests/a.py" } } });
  page.post({ type: "event", event: { type: "tool_result", call_id: "t", name: "run_tests", ok: false, output: FAILED_RUN } });
  const out = view(rowsOf(page.log)[0]);
  assert.equal(out.title, "Esegue i test in tests/a.py");
  assert.equal(out.badge, "Test falliti");
  assert.match(out.meta, /^3 righe/);
});

test("the activity line: thinking tokens, one playful word per turn (off with the setting), its spans reused", () => {
  const page = live();
  const activity = page.byId("activity");
  page.event({ type: "activity", phase: "thinking", elapsed_s: 4, output_tokens: 2100, thinking_tokens: 1400 });
  const [, phase, , meta] = activity.children;
  assert.ok(require("../lib/tool_step_text") === S);
  assert.match(meta.textContent, /2\.1k tokens · 1\.4k thinking · esc to interrupt/);
  assert.notEqual(phase.textContent, "Thinking…");                            // a playful word…
  assert.equal(phase.title, "Thinking…");                                      // …the plain phase in its tooltip
  page.event({ type: "activity", phase: "tool:run_shell", tool: "run_shell", elapsed_s: 5 });
  assert.equal(activity.children[1], phase);                                   // the same span, only its text changed
  assert.equal(phase.textContent, "Running run_shell…");
  page.post({ type: "options", options: { playfulWords: false } });
  page.event({ type: "activity", phase: "thinking", elapsed_s: 6 });
  assert.equal(phase.textContent, "Thinking…");
  assert.equal(phase.title, "");
});

test("an edit still shows its diff at once and opens its tab when clicked; a file row opens a tab", () => {
  const page = live();
  page.event({ type: "tool_call", call_id: "e", name: "edit_file", arguments: { path: "/w/app.py", old_text: "a + b", new_text: "b + a" } });
  page.event({ type: "tool_result", call_id: "e", name: "edit_file", ok: true, output: "Edited app.py" });
  page.event({ type: "tool_call", call_id: "r", name: "read_file", arguments: { path: "/w/src/calc.py" } });
  const [edit, read] = rowsOf(page.log);
  assert.ok(edit.open && edit.codeBlock && edit.step.built);
  assert.equal(edit.querySelector("tool-result").textContent, "Added 1 lines, removed 1");
  assert.equal(view(edit).title, "Edit app.py");
  assert.equal(view(edit).arg, "/w/app.py");                                   // the path the title does not say
  assert.equal(view(read).title, "Read calc.py");
  edit.children[0].click();
  read.children[0].click();
  assert.deepEqual(page.posted.filter((m) => m.type === "openTool").map((m) => [m.name, m.state]),
    [["edit_file", "done"], ["read_file", "running"]]);
});

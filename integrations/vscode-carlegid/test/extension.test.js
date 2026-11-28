"use strict";

/**
 * The extension loaded under Node with a fake "vscode" module: activation registers every contributed command,
 * a chat turn goes through the engine API as expected, permission requests are never answered by themselves,
 * plan approval and per-hunk rejection send the right requests.
 */

const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("path");
const { createFakeVscode, withFakeVscode, fakeContext } = require("./fake_vscode");

const manifest = require(path.join(__dirname, "..", "package.json"));

function sse(events) {
  const text = events.map((e) => `data: ${JSON.stringify(e)}\n\n`).join("");
  return new ReadableStream({ start(c) { c.enqueue(new TextEncoder().encode(text)); c.close(); } });
}

/** A fake engine: records the requests, answers by route. */
function fakeEngine(routes) {
  const calls = [];
  const fetchImpl = async (url, options = {}) => {
    const { pathname } = new URL(url);
    const body = options.body ? JSON.parse(options.body) : undefined;
    calls.push({ method: options.method || "GET", path: pathname, body });
    for (const [pattern, handler] of routes) {
      const match = pathname.match(pattern);
      if (match && (!handler.method || handler.method === (options.method || "GET"))) {
        const result = await handler.reply(body, match);
        if (result && result.events) return { ok: true, status: 200, body: sse(result.events) };
        const status = (result && result.httpStatus) || 200;
        const text = JSON.stringify(result && result.httpStatus ? result.body : result);
        return { ok: status < 300, status, statusText: "", json: async () => JSON.parse(text), text: async () => text };
      }
    }
    return { ok: false, status: 404, statusText: "Not Found", json: async () => ({ detail: "Not Found" }), text: async () => "" };
  };
  return { calls, fetchImpl };
}

const tick = () => new Promise((resolve) => setTimeout(resolve, 10));

test("activation registers every command contributed in package.json", async () => {
  const fake = createFakeVscode({ language: "it" });
  const engine = fakeEngine([]);
  const saved = globalThis.fetch;
  globalThis.fetch = engine.fetchImpl;
  try {
    await withFakeVscode(fake.vscode, async () => {
      const extension = require("../extension");
      const context = fakeContext();
      const api = extension.activate(context);
      assert.ok(api.app);
      for (const { command } of manifest.contributes.commands) assert.ok(fake.commands.has(command), `not registered: ${command}`);
      await tick();
      extension.deactivate();
    });
  } finally {
    globalThis.fetch = saved;
  }
});

test("a turn: chat created for the workspace, events streamed, permissions left to the user", async () => {
  const fake = createFakeVscode({ language: "it", settings: { shareContext: false } });
  const permission = { type: "permission_request", request_id: "req1", tool: "run_shell", summary: "ls" };
  const engine = fakeEngine([
    [/^\/api\/conversations$/, { method: "POST", reply: () => ({ id: "c1" }) }],
    [/^\/api\/conversations\/c1$/, { method: "PATCH", reply: (body) => ({ id: "c1", ...body }) }],
    [/^\/api\/chat$/, { method: "POST", reply: () => ({ events: [
      { type: "conversation", conversation: { id: "c1" } },
      { type: "activity", phase: "thinking", elapsed_s: 1, output_tokens: 10 },
      { type: "token", text: "Hi" }, permission,
      { type: "attachment", file: { id: "p1", kind: "plan", message_id: "m1", text: "1. a", status: "pending" } },
      { type: "done" }] }) }],
    [/^\/api\/permissions\/req1$/, { method: "POST", reply: () => ({ ok: true }) }],
    [/^\/api\/plans\/m1\/p1$/, { method: "PATCH", reply: (body) => ({ id: "p1", message_id: "m1", text: "1. a", status: body.status }) }],
  ]);
  await withFakeVscode(fake.vscode, async () => {
    const { CarlEgidApp } = require("../src/app");
    const { ChatPanel } = require("../src/chat_panel");
    const context = fakeContext();
    const app = new CarlEgidApp(context);
    app.client.fetchImpl = engine.fetchImpl;
    app.workspaceFolder = () => "/home/me/project";
    const panel = new ChatPanel(app, {});
    panel.notifyPermission = () => {};                         // the notification is a user prompt: not answered here
    const seen = [];
    app.on("event", (event) => seen.push(event.type));
    await app.setOptions({ effort: "deep", verification: "thorough", planMode: true });
    await app.send("Refactor the parser");
    assert.deepEqual(seen, ["conversation", "activity", "token", "permission_request", "attachment", "done"]);
    const chat = engine.calls.find((c) => c.path === "/api/chat");
    assert.deepEqual(
      [chat.body.conversation_id, chat.body.effort, chat.body.verification, chat.body.plan_mode, chat.body.plan_approved,
        chat.body.full_access, chat.body.language],
      ["c1", "deep", "thorough", true, false, false, "it"]);
    assert.equal(chat.body.model, "qwen3.5:9b");                    // the owner's default model is sent (0.17.0)
    assert.equal(chat.body.self_note, undefined);                   // no self note: CarlEgid has no persons
    // The new chat remembers the project folder and "Plan first" (conversation.plan_mode, as in the web interface)
    assert.deepEqual(engine.calls.find((c) => c.method === "PATCH").body, { code_folder: "/home/me/project", plan_mode: true });
    assert.ok(!engine.calls.some((c) => c.path.startsWith("/api/permissions")), "no decision without a click");
    assert.equal(app.attachments[0].kind, "plan");
    assert.equal(app.busy, false);

    // The user's click in the panel
    await panel.onMessage({ type: "permission", request: "req1", decision: "deny" });
    assert.deepEqual(engine.calls.at(-1), { method: "POST", path: "/api/permissions/req1", body: { decision: "deny" } });

    // Approve the plan: status saved, then a turn with plan_approved
    await panel.onMessage({ type: "plan", action: "approve", message: "m1", attachment: "p1", text: "1. a" });
    await tick();
    while (app.busy) await tick();
    const patch = engine.calls.find((c) => c.path === "/api/plans/m1/p1");
    assert.deepEqual(patch.body, { status: "approved" });
    const second = engine.calls.filter((c) => c.path === "/api/chat").at(-1);
    assert.deepEqual([second.body.message, second.body.plan_approved, second.body.plan_mode], ["1. a", true, false]);
  });
});

test("review: hunks listed by the engine, reject sends the hunk, undo needs a confirmation", async () => {
  const fake = createFakeVscode();
  const file = { path: "/p/a.py", relative: "a.py", status: "modified", original: "a\nb\n", current: "a\nB\n",
    hunks: [{ id: "h1", old_start: 2, old_lines: 1, new_start: 2, new_lines: 1, removed: ["b\n"], added: ["B\n"], status: "pending" }],
    added: 1, removed: 1, pending: 1 };
  const engine = fakeEngine([
    [/^\/api\/editor\/capabilities$/, { reply: () => ({ api: 2, features: ["changes", "hunks", "undo_turn"] }) }],
    [/^\/api\/editor\/changes\/c1$/, { reply: () => ({ checkpoint: { id: 4, label: "t" }, files: [file], pending: 1 }) }],
    [/^\/api\/editor\/changes\/c1\/reject$/, { method: "POST", reply: () => ({ file: { ...file, hunks: [], pending: 0 } }) }],
    [/^\/api\/editor\/changes\/c1\/undo$/, { method: "POST", reply: () => ({ restored: ["/p/a.py"] }) }],
  ]);
  await withFakeVscode(fake.vscode, async () => {
    const { CarlEgidApp } = require("../src/app");
    const { ReviewController } = require("../src/review");
    const context = fakeContext();
    context.state.set("carlegid.conversationId", "c1");
    const app = new CarlEgidApp(context);
    app.client.fetchImpl = engine.fetchImpl;
    const status = { pending: 0, setPendingHunks(count) { this.pending = count; } };
    const review = new ReviewController(app, status);
    await review.refresh();
    assert.equal(status.pending, 1);
    const roots = review.getChildren();
    assert.equal(roots[0].file.path, "/p/a.py");
    assert.equal(roots[0].children[0].hunk.id, "h1");
    await review.rejectHunk("/p/a.py", "h1");
    const reject = engine.calls.find((c) => c.path.endsWith("/reject"));
    assert.deepEqual([reject.body.path, reject.body.hunk_id, reject.body.checkpoint, reject.body.hunk.added], ["/p/a.py", "h1", 4, ["B\n"]]);
    // Undo: the modal is dismissed (undefined) -> nothing is sent
    await review.undoTurn();
    assert.ok(!engine.calls.some((c) => c.path.endsWith("/undo")));
    review.dispose();
  });
});

test("problems and test results: the engine feeds go to the Problems panel and the Testing view", async () => {
  const fake = createFakeVscode();
  const sets = new Map();
  fake.vscode.languages.createDiagnosticCollection = () => ({
    set: (uri, rows) => sets.set(uri.fsPath, rows), clear: () => sets.clear(), dispose() {} });
  fake.vscode.Uri = { file: (fsPath) => ({ fsPath, path: fsPath }) };
  fake.vscode.Range = class { constructor(...args) { this.args = args; } };
  fake.vscode.Diagnostic = class { constructor(range, message, severity) { Object.assign(this, { range, message, severity }); } };
  fake.vscode.TestMessage = class { constructor(message) { this.message = message; } };
  fake.vscode.TestRunRequest = class {};
  const outcomes = [];
  const makeCollection = () => {
    const map = new Map();
    return { add: (item) => map.set(item.id, item), forEach: (fn) => map.forEach((item) => fn(item)),
      replace: (items) => { map.clear(); items.forEach((item) => map.set(item.id, item)); } };
  };
  const controller = {
    items: makeCollection(),
    createTestItem: (id, label, uri) => ({ id, label, uri, children: makeCollection() }),
    createRunProfile() {},
    createTestRun: () => ({ passed: (i) => outcomes.push([i.id, "passed"]), failed: (i, m) => outcomes.push([i.id, "failed", m.message]),
      errored: (i) => outcomes.push([i.id, "errored"]), skipped: (i) => outcomes.push([i.id, "skipped"]), enqueued() {}, end() {} }),
    dispose() {},
  };
  fake.vscode.tests = { createTestController: () => controller };
  const engine = fakeEngine([
    [/^\/api\/editor\/capabilities$/, { reply: () => ({ api: 2, features: ["diagnostics", "evidence"] }) }],
    [/^\/api\/editor\/diagnostics\/c1$/, { reply: () => ({ diagnostics: [
      { file: "/p/calc.py", line: 7, severity: "error", message: "division by zero", source: "CarlEgid review", code: "logic" },
      { file: "/p/calc.py", line: 3, severity: "warning", message: "unused import", source: "CarlEgid ruff", code: "F401" }] }) }],
    [/^\/api\/editor\/evidence\/c1$/, { reply: () => ({ tests: [
      { id: "tests/t.py::test_a", file: "tests/t.py", path: "/p/tests/t.py", names: ["test_a"], status: "passed", flags: [] },
      { id: "tests/t.py::test_b", file: "tests/t.py", path: "/p/tests/t.py", names: ["test_b"], status: "failed", flags: ["regression"] }] }) }],
  ]);
  await withFakeVscode(fake.vscode, async () => {
    const { CarlEgidApp } = require("../src/app");
    const { ProblemsController } = require("../src/problems");
    const { TestingController } = require("../src/testing");
    const context = fakeContext();
    context.state.set("carlegid.conversationId", "c1");
    const app = new CarlEgidApp(context);
    app.client.fetchImpl = engine.fetchImpl;
    const problems = new ProblemsController(app);
    await problems.refresh();
    const rows = sets.get("/p/calc.py");
    assert.deepEqual(rows.map((d) => [d.range.args[0], d.message, d.severity, d.source, d.code]),
      [[6, "division by zero", 0, "CarlEgid review", "logic"], [2, "unused import", 1, "CarlEgid ruff", "F401"]]);
    problems.clear();
    assert.equal(sets.size, 0);
    const testing = new TestingController(app, () => {});
    await testing.refresh();
    assert.deepEqual(outcomes.map((o) => o.slice(0, 2)), [["test:tests/t.py::test_a", "passed"], ["test:tests/t.py::test_b", "failed"]]);
    assert.match(outcomes[1][2], /regression/);
  });
});

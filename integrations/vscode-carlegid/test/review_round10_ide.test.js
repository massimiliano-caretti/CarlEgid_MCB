"use strict";

/** Review round 10 (VS Code slice): races of the refreshes, live diffs of several calls, worktree paths, tool rows. */

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const os = require("os");
const path = require("path");
const { createFakeVscode, withFakeVscode } = require("./fake_vscode");
const T = require("../lib/tool_rows");

const fill = (text, params) => text.replace(/\{(\w+)\}/g, (_, k) => String(params?.[k]));

/** A promise and its resolver, to answer the requests of a test in the order it wants. */
function deferred() {
  let resolve;
  const promise = new Promise((done) => { resolve = done; });
  return { promise, resolve };
}

test("Changes view: an older refresh answering last does not overwrite the newer one", async () => {
  const fake = createFakeVscode();
  await withFakeVscode(fake.vscode, async () => {
    const { ReviewController } = require("../src/review");
    const answers = [deferred(), deferred()];
    let calls = 0;
    const app = {
      on: () => ({ dispose() {} }), emit() {}, conversationId: "c1", busy: false, t: fill,
      client: { has: async (feature) => feature === "changes", request: () => answers[calls++].promise },
    };
    const review = new ReviewController(app, { setPendingHunks() {} });
    const first = review.refresh();
    await new Promise(setImmediate);
    const second = review.refresh();
    await new Promise(setImmediate);
    answers[1].resolve({ pending: 2, files: [], checkpoint: { id: 9 } });
    await second;
    answers[0].resolve({ pending: 7, files: [], checkpoint: { id: 8 } });
    await first;
    assert.equal(review.pending, 2);
    assert.equal(review.checkpoint(), 9);
    review.dispose();
  });
});

/** A fake Testing API: enough for the TestingController (items, runs). */
function fakeTests(fake) {
  const runs = [];
  fake.vscode.tests = {
    createTestController: () => ({
      items: { replace() {}, forEach() {} },
      createRunProfile() {},
      createTestItem: () => ({ children: { add() {}, forEach() {} } }),
      createTestRun: () => {
        const run = { ended: 0, enqueued() {}, passed() {}, failed() {}, end() { this.ended += 1; } };
        runs.push(run);
        return run;
      },
      dispose() {},
    }),
  };
  return runs;
}

test("Testing view: Run with CarlEgid closes its run even when sending the request fails", async () => {
  const fake = createFakeVscode();
  const runs = fakeTests(fake);
  await withFakeVscode(fake.vscode, async () => {
    const { TestingController } = require("../src/testing");
    let disposed = false;
    const app = {
      on: () => ({ dispose() {} }), emit() {}, conversationId: "c1", busy: false, t: fill,
      send: async () => { throw new Error("engine not reachable"); },
      client: { has: async () => true, request: async () => null },
    };
    const testing = new TestingController(app, () => {});
    const token = { isCancellationRequested: false, onCancellationRequested: () => ({ dispose() { disposed = true; } }) };
    await assert.rejects(testing.runWithCarlEgid({ include: [] }, token), /engine not reachable/);
    assert.equal(runs.length, 1);
    assert.equal(runs[0].ended, 1);
    assert.ok(disposed, "the cancellation listener is disposed");
  });
});

test("Testing view: an older evidence refresh answering last is dropped", async () => {
  const fake = createFakeVscode();
  fakeTests(fake);
  await withFakeVscode(fake.vscode, async () => {
    const { TestingController } = require("../src/testing");
    const answers = [deferred(), deferred()];
    let calls = 0;
    const app = {
      on: () => ({ dispose() {} }), emit() {}, conversationId: "c1", busy: false, t: fill,
      client: { has: async () => true, request: () => answers[calls++].promise },
    };
    const testing = new TestingController(app, () => {});
    const first = testing.refresh();
    await new Promise(setImmediate);
    const second = testing.refresh();
    await new Promise(setImmediate);
    answers[1].resolve({ tests: [{ id: "new" }] });
    await second;
    answers[0].resolve({ tests: [{ id: "old" }] });
    await first;
    assert.deepEqual(testing.evidence, { tests: [{ id: "new" }] });
  });
});

test("Live diff: a second edit of the same file keeps its preview when the first one is written", async () => {
  const fake = createFakeVscode();
  const folder = fs.mkdtempSync(path.join(os.tmpdir(), "carlegid-live-"));
  const file = path.join(folder, "a.txt");
  fs.writeFileSync(file, "one\ntwo\nthree\n");
  const listeners = {};
  fake.vscode.Uri = { file: (p) => ({ fsPath: p, path: p, with: () => ({}) }) };
  try {
    await withFakeVscode(fake.vscode, async () => {
      const { LiveDiffController } = require("../src/live_diff");
      const app = {
        on: (name, listener) => { listeners[name] = listener; return { dispose() {} }; },
        workspaceFolder: () => folder, t: fill,
      };
      const live = new LiveDiffController(app, null);
      listeners.event({ type: "tool_call", call_id: "1", name: "edit_file", arguments: { path: "a.txt", old_text: "one\n", new_text: "ONE\n" } });
      listeners.event({ type: "tool_call", call_id: "2", name: "edit_file", arguments: { path: "a.txt", old_text: "three\n", new_text: "THREE\n" } });
      assert.equal(live.pending.get(file).callId, "2");
      // The engine writes the first edit, then reports it
      fs.writeFileSync(file, "ONE\ntwo\nthree\n");
      listeners.event({ type: "tool_result", call_id: "1", ok: true });
      await new Promise(setImmediate);
      const entry = live.pending.get(file);
      assert.ok(entry, "the preview of the second call stays");
      assert.equal(entry.proposed, "ONE\ntwo\nTHREE\n", "recomputed on the text just written");
      // A denied first call leaves the second one alone; its own result clears it
      listeners.event({ type: "tool_result", call_id: "2", ok: false });
      await new Promise(setImmediate);
      assert.equal(live.pending.size, 0);
      live.dispose();
    });
  } finally {
    fs.rmSync(folder, { recursive: true, force: true });
  }
});

test("Worktree: a changed path that leaves the worktree or the project is never opened", async () => {
  const fake = createFakeVscode();
  const opened = [];
  fake.vscode.commands.executeCommand = (...args) => { opened.push(args[0]); return Promise.resolve(); };
  fake.vscode.Uri = { file: (p) => ({ fsPath: p }) };
  await withFakeVscode(fake.vscode, async () => {
    const { ChatWorkspace, insideFolder } = require("../src/chat_workspace");
    assert.equal(insideFolder("/w", "src/a.py"), path.resolve("/w/src/a.py"));
    assert.equal(insideFolder("/w", "..foo"), path.resolve("/w/..foo"));
    assert.equal(insideFolder("/w", "../etc/passwd"), null);
    assert.equal(insideFolder("/w", "/etc/passwd"), null);
    assert.equal(insideFolder("/w", ""), null);
    const workspace = new ChatWorkspace({ t: fill });
    await workspace.openChange({ path: "/tmp/wt", source: "/tmp/project" }, { path: "../../etc/passwd" });
    assert.deepEqual(opened, []);
  });
});

test("Worktree: an engine answering 204 is a chat without a worktree (no TypeError)", async () => {
  const fake = createFakeVscode();
  await withFakeVscode(fake.vscode, async () => {
    const { ChatWorkspace } = require("../src/chat_workspace");
    const workspace = new ChatWorkspace({ t: fill, client: { request: async () => null } });
    assert.equal(await workspace.worktree("c1"), undefined);
    assert.deepEqual(fake.messages, [["warning", "Open a code folder in this chat first"]]);
  });
});

test("Chat commands: /goal and /fork answered with no body do not throw", async () => {
  const fake = createFakeVscode();
  await withFakeVscode(fake.vscode, async () => {
    const { ChatCommands } = require("../src/chat_commands");
    let setTo = null;
    const app = {
      conversationId: "c1", busy: false, t: fill, setConversation: async (id) => { setTo = id; },
      client: { request: async (url) => (url === "/api/conversations/c1" ? { messages: [{ id: 5, role: "assistant" }] } : null) },
    };
    const commands = new ChatCommands(app, { post() {} });
    assert.deepEqual(await commands.run("goal", ""), {});
    assert.equal(await commands.run("fork", ""), undefined);
    assert.equal(setTo, null);
    assert.ok(!fake.messages.some((m) => m[0] === "error"), JSON.stringify(fake.messages));
  });
});

test("Tool rows: Windows paths shortened, id-less tool messages paired in order, an empty read is 0 lines", () => {
  assert.equal(T.title("read_file", { path: "C:\\work\\app\\calc.py" }, "C:\\work\\app").detail, "calc.py");
  assert.equal(T.title("read_file", { path: "/work/app/calc.py" }, "/work/app/").detail, "calc.py");
  const stored = T.rowsFromMessages([
    { id: 1, role: "assistant", tool_calls: [{ name: "read_file", arguments: "{\"path\":\"a\"}" }, { name: "run_shell", arguments: {} }] },
    { role: "tool", content: "A" },
    { role: "tool", content: "B", tool_ok: false },
    { id: 2, role: "assistant", tool_calls: [{ id: "x", name: "read_file", arguments: {} }] },
    { role: "tool", tool_call_id: "x", content: "X" },
  ]);
  assert.deepEqual(stored[0].rows.map((row) => [row.output, row.ok]), [["A", true], ["B", false]]);
  assert.deepEqual(stored[1].rows.map((row) => row.output), ["X"]);
  assert.equal(T.result("read_file", "", true).summary, "0 lines");
});

test("Status bar: the model name in the tooltip's code span is not escaped (no backslashes shown)", async () => {
  const fake = createFakeVscode();
  await withFakeVscode(fake.vscode, async () => {
    const { codeSpan, escapeMd } = require("../src/status");
    assert.equal(codeSpan("qwen3-coder:30b"), "`qwen3-coder:30b`");
    assert.equal(codeSpan("a`b"), "`ab`");
    assert.equal(escapeMd("a-b"), "a\\-b");
  });
});

/** A fake text document of these lines (enough for actionContext). */
function fakeDocument(lines) {
  return {
    uri: { scheme: "file", fsPath: "/w/a.py" }, languageId: "python", lineCount: lines.length,
    lineAt: (line) => ({ text: lines[line] }),
    getText: (range) => {
      if (!range) return lines.join("\n");
      const last = Math.min(range.end.line, lines.length - 1);
      const out = lines.slice(range.start.line, last + 1);
      out[out.length - 1] = out[out.length - 1].slice(0, range.end.line > last ? undefined : range.end.character);
      out[0] = out[0].slice(range.start.character);
      return out.join("\n");
    },
  };
}

/** Real Range / Position classes for the code-action tests. */
function realRanges(fake) {
  class Position { constructor(line, character) { this.line = line; this.character = character; } }
  class Range {
    constructor(a, b, c, d) {
      this.start = new Position(a, b);
      this.end = new Position(c, d);
    }
    get isEmpty() { return this.start.line === this.end.line && this.start.character === this.end.character; }
    intersection() { return this; }
  }
  fake.vscode.Range = Range;
  fake.vscode.Position = Position;
  fake.vscode.workspace.asRelativePath = (uri) => String(uri.fsPath || uri).replace("/w/", "");
  return Range;
}

test("Fix this problem: a problem over several lines sends all of them, the last one included", async () => {
  const fake = createFakeVscode();
  const Range = realRanges(fake);
  const lines = ["a = 1", "def f(", "    x,", "    y):", "    return x", "b = 2"];
  const document = fakeDocument(lines);
  fake.vscode.workspace.openTextDocument = async () => document;
  const handlers = {};
  fake.vscode.commands.registerCommand = (name, handler) => { handlers[name] = handler; return { dispose() {} }; };
  await withFakeVscode(fake.vscode, async () => {
    const codeActions = require("../src/code_actions");
    const sent = [];
    codeActions.register({ t: fill }, async (text) => sent.push(text));
    const diagnostic = { range: new Range(1, 4, 3, 7), message: "bad signature", severity: 0 };
    await handlers["carlegid.fixDiagnostic"]({ fsPath: "/w/a.py" }, diagnostic.range, [diagnostic]);
    assert.match(sent[0], /File: a\.py \(lines 2-4\)/);
    assert.match(sent[0], /def f\(\n {4}x,\n {4}y\):/);
    // One line: the lines around it
    const single = { range: new Range(4, 4, 4, 12), message: "x unused", severity: 1 };
    await handlers["carlegid.fixDiagnostic"]({ fsPath: "/w/a.py" }, single.range, [single]);
    assert.match(sent[1], /\(lines 2-6\)/);                        // 3 lines before, the file ends 1 line after
  });
});

test("Editor context: the active file's problems come first, other files' errors cannot push them out", async () => {
  const fake = createFakeVscode();
  const active = { toString: () => "file:///w/a.py", fsPath: "/w/a.py" };
  const other = { toString: () => "file:///w/b.py", fsPath: "/w/b.py" };
  fake.vscode.window.activeTextEditor = {
    document: { uri: Object.assign(active, { scheme: "file" }), languageId: "python", getText: () => "" },
    selection: { isEmpty: true }, visibleRanges: [],
  };
  fake.vscode.DiagnosticSeverity = { Error: 0, Warning: 1 };
  const diag = (line, severity, message) => ({ range: { start: { line } }, severity, message });
  const many = Array.from({ length: 60 }, (_, i) => diag(i, 0, `other ${i}`));
  fake.vscode.languages.getDiagnostics = () => [[other, many], [active, [diag(3, 1, "mine")]]];
  fake.vscode.workspace.asRelativePath = (uri) => uri.fsPath.replace("/w/", "");
  await withFakeVscode(fake.vscode, async () => {
    const { collectContext } = require("../src/editor_context");
    const context = collectContext({ workspaceFolder: () => "/w" });
    assert.equal(context.diagnostics.length, 40);
    assert.deepEqual([context.diagnostics[0].file, context.diagnostics[0].message], ["a.py", "mine"]);
  });
});

test("Commands answered with no body (204): compact, review my diff and /init do not throw", async () => {
  const fake = createFakeVscode();
  fake.vscode.window.withProgress = (_, task) => task();
  await withFakeVscode(fake.vscode, async () => {
    const { compactChat } = require("../src/compact");
    const { reviewDiff } = require("../src/review_diff");
    const { initProject } = require("../src/init_project");
    const app = { conversationId: "c1", t: fill, workspaceFolder: () => "/w",
      client: { has: async () => true, request: async () => null } };
    assert.deepEqual(await compactChat(app), {});
    assert.deepEqual(await reviewDiff(app, { show() {} }), {});
    assert.deepEqual(await initProject(app), {});
    assert.ok(!fake.messages.some((m) => m[0] === "error"), JSON.stringify(fake.messages));
  });
});

test("Problems panel: an older refresh answering last is dropped", async () => {
  const fake = createFakeVscode();
  const shown = [];
  fake.vscode.languages.createDiagnosticCollection = () => ({ clear() {}, set: (uri, rows) => shown.push(rows.length), dispose() {} });
  await withFakeVscode(fake.vscode, async () => {
    const { ProblemsController } = require("../src/problems");
    const answers = [deferred(), deferred()];
    let calls = 0;
    const app = { on: () => ({ dispose() {} }), emit() {}, conversationId: "c1", workspaceFolder: () => "/w",
      client: { has: async () => true, request: () => answers[calls++].promise } };
    const problems = new ProblemsController(app);
    let showed = null;
    problems.show = (rows) => { showed = rows; };
    const first = problems.refresh();
    await new Promise(setImmediate);
    const second = problems.refresh();
    await new Promise(setImmediate);
    answers[1].resolve({ diagnostics: [{ file: "/w/new.py", line: 1, message: "new" }] });
    await second;
    answers[0].resolve({ diagnostics: [{ file: "/w/old.py", line: 1, message: "old" }] });
    await first;
    assert.deepEqual(showed.map((row) => row.message), ["new"]);
  });
});

test("@folder: the workspace root (\".\") lists every file; a dot folder keeps its name", async () => {
  const fake = createFakeVscode();
  await withFakeVscode(fake.vscode, async () => {
    const { MentionResolver } = require("../src/mentions");
    const resolver = new MentionResolver({ workspaceFolder: () => "/w" });
    resolver.files = { at: Date.now(), paths: ["a.py", "src/b.py", ".github/ci.yml"] };
    assert.deepEqual((await resolver.folder(".")).text.split("\n"), [".github/ci.yml", "a.py", "src/b.py"]);
    assert.equal((await resolver.folder("./")).label, "./");
    assert.deepEqual((await resolver.folder(".github")).text, "ci.yml");
    assert.deepEqual((await resolver.folder("./src/")).text, "b.py");
    assert.equal(await resolver.folder("missing"), null);
  });
});

test("Voice input: the Windows build of sox (no rec) records with sox -d", () => {
  const { recorderCommand } = require("../lib/recorder");
  const only = (...names) => (name) => (names.includes(name) ? `C:/sox/${name}.exe` : null);
  const command = recorderCommand("win32", only("sox"), "C:/a.wav");
  assert.equal(command.program, "sox");
  assert.deepEqual(command.args, ["-q", "-d", "-c", "1", "-r", "16000", "C:/a.wav"]);
  assert.equal(recorderCommand("win32", only("rec", "sox"), "C:/a.wav").program, "rec");
});

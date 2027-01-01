"use strict";

/**
 * Jump to the next edit (carlegid.completion.nextEdit, GRK-05) under the fake "vscode" module:
 *  - off by default: no listener, no request, the inline completion's keystrokes do nothing more;
 *  - on: a keystroke only restarts the idle timer, the document is asked after the pause, the next keystroke aborts
 *    the request in flight, a result is kept per document version, a change in a caller's file asks again;
 *  - the jump opens the right incompatible caller, a caller fixed in the editor is skipped, none left says so;
 *  - the inline completion answers while a next-edit request is pending (it never waits for it).
 * What these tests cannot show (the status bar on screen, the keybinding) needs a real VS Code window.
 */

const test = require("node:test");
const assert = require("node:assert/strict");
const { createFakeVscode, withFakeVscode, fakeContext, EventEmitter } = require("./fake_vscode");
const N = require("../lib/next_edit");

const tick = (ms = 10) => new Promise((resolve) => setTimeout(resolve, ms));
/** Waits for something that is about to happen, however loaded the computer is; the caller's assert decides. */
const until = async (happened, ms = 3000) => { for (const end = Date.now() + ms; !happened() && Date.now() < end;) await tick(5); };

class Position { constructor(line, character) { this.line = line; this.character = character; } }
class Range { constructor(a, b) { this.start = a; this.end = b; } }
class InlineCompletionItem { constructor(insertText, range) { this.insertText = insertText; this.range = range; } }
class MarkdownString {
  constructor(value = "") { this.value = value; }
  appendMarkdown(text) { this.value += text; return this; }
  appendCodeblock(text) { this.value += `\n${text}\n`; return this; }
}

const uriOf = (fsPath) => ({ scheme: "file", fsPath, path: fsPath, toString: () => `file://${fsPath}` });

function textDocument(fsPath, text, version = 1) {
  const lines = () => document.text.split("\n");
  const offsetAt = (p) => lines().slice(0, p.line).reduce((n, l) => n + l.length + 1, 0) + p.character;
  const document = {
    uri: uriOf(fsPath), languageId: "python", version, text, isClosed: false, wholeReads: 0,
    get lineCount() { return lines().length; },
    lineAt: (line) => ({ text: lines()[line] }),
    offsetAt,
    positionAt: (o) => { const b = document.text.slice(0, Math.max(0, Math.min(o, document.text.length))).split("\n"); return new Position(b.length - 1, b[b.length - 1].length); },
    getText: (range) => {
      if (!range) { document.wholeReads += 1; return document.text; }
      return document.text.slice(offsetAt(range.start), offsetAt(range.end));
    },
  };
  return document;
}

function edit(document, text) {
  document.text = text;
  document.version += 1;
  return { document, contentChanges: [{ text: "x" }] };
}

const cancellation = () => ({ isCancellationRequested: false, onCancellationRequested() { return { dispose() {} }; } });

function setup({ nextEdit, idleMs = 20 }) {
  const fake = createFakeVscode({ settings: { "completion.debounceMs": 0, "completion.nextEdit": nextEdit } });
  const events = { change: new EventEmitter(), save: new EventEmitter(), close: new EventEmitter(), active: new EventEmitter() };
  const shown = [];
  const contexts = [];
  const items = [];
  const documents = new Map();
  Object.assign(fake.vscode, { Position, Range, InlineCompletionItem, MarkdownString, StatusBarAlignment: { Right: 2 },
    Uri: { file: uriOf } });
  Object.assign(fake.vscode.workspace, {
    onDidChangeTextDocument: events.change.event, onDidSaveTextDocument: events.save.event,
    onDidCloseTextDocument: events.close.event, asRelativePath: (u) => u.fsPath.replace("/p/", ""),
    getWorkspaceFolder: () => ({ uri: { fsPath: "/p" } }), workspaceFolders: [{ uri: { fsPath: "/p" } }],
    openTextDocument: async (uri) => documents.get(uri.fsPath),
  });
  fake.vscode.workspace.textDocuments = [];                  // the documents open in the editor
  Object.assign(fake.vscode.window, {
    onDidChangeActiveTextEditor: events.active.event,
    createStatusBarItem: (id) => {
      const item = { id, visible: false, show() { this.visible = true; }, hide() { this.visible = false; }, dispose() { this.disposed = true; } };
      items.push(item);
      return item;
    },
    showTextDocument: async (document, options) => {
      shown.push({ path: document.uri.fsPath, line: options.selection.start.line, character: options.selection.start.character });
      fake.vscode.window.activeTextEditor = { document };
    },
  });
  fake.vscode.commands.executeCommand = async (name, key, value) => { if (name === "setContext") contexts.push([key, value]); };
  return { fake, events, shown, contexts, items, documents, idleMs };
}

function engine(calls, answer) {
  const reply = (body) => ({ ok: true, status: 200, statusText: "", json: async () => body, text: async () => JSON.stringify(body) });
  return async (url, options = {}) => {
    const { pathname } = new URL(url);
    const body = options.body ? JSON.parse(options.body) : undefined;
    calls.push({ path: pathname, body, signal: options.signal });
    if (pathname === "/api/editor/capabilities") return reply({ api: 3, features: ["complete", "next_edit"] });
    if (pathname === "/api/editor/complete/status") return reply({ available: true, model: "m", reason: "ok" });
    if (pathname === "/api/editor/complete") return reply({ completion: "a + b", model: "m", reason: "ok" });
    if (pathname === "/api/editor/next-edit") {
      await new Promise((resolve, reject) => {
        const timer = setTimeout(resolve, answer.delay || 0);
        if (options.signal) options.signal.addEventListener("abort", () => { clearTimeout(timer); reject(Object.assign(new Error("aborted"), { name: "AbortError" })); });
      });
      return reply(answer.body(body));
    }
    return { ok: false, status: 404, statusText: "", json: async () => ({}), text: async () => "" };
  };
}

const LIB = "def area(width, height, depth):\n    return width * height * depth\n";
const MAIN = "from lib import area\n\n\nprint(area(2, 3))\n";
const TARGETS = [
  { path: "/p/main.py", rel: "main.py", line: 4, text: "print(area(2, 3))", certain: true, symbol: "area" },
  { path: "/p/other.py", rel: "other.py", line: 1, text: "x = area(1)", certain: false, symbol: "area" },
];

test("next edit: off by default, nothing listens and no request is made", async () => {
  const env = setup({ nextEdit: undefined });
  const calls = [];
  await withFakeVscode(env.fake.vscode, async () => {
    const { CarlEgidApp } = require("../src/app");
    const { InlineCompletion } = require("../src/inline_completion");
    require("../lib/next_edit").LIMITS.idleMs = env.idleMs;     // the instance the extension loaded
    const app = new CarlEgidApp(fakeContext());
    app.client.fetchImpl = engine(calls, { body: () => ({ targets: TARGETS }) });
    const inline = new InlineCompletion(app);
    assert.equal(inline.nextEdit.enabled, false);
    assert.equal(env.events.change.listeners.size, 0);
    const lib = textDocument("/p/lib.py", LIB);
    env.events.change.fire(edit(lib, `${LIB}x = area(`));
    const items = await inline.provideInlineCompletionItems(lib, new Position(2, 9), {}, cancellation());
    assert.equal(items[0].insertText, "a + b");
    await tick(60);
    assert.equal(calls.filter((c) => c.path === "/api/editor/next-edit").length, 0);
    await env.fake.commands.get("carlegid.nextEdit")();
    assert.match(env.fake.messages.at(-1)[1], /carlegid\.completion\.nextEdit/);
    inline.dispose();
  });
});

test("next edit: asked after the pause, aborted by the next keystroke, kept per version, jump to the right caller", async () => {
  const env = setup({ nextEdit: true });
  const calls = [];
  // only lib.py has a changed signature
  const answer = { delay: 0, body: (request) => (request.path === "/p/lib.py"
    ? { changes: [{ symbol: "area", line: 1 }], targets: TARGETS, baseline: "commit" } : { changes: [], targets: [] }) };
  await withFakeVscode(env.fake.vscode, async () => {
    const { CarlEgidApp } = require("../src/app");
    const { InlineCompletion } = require("../src/inline_completion");
    require("../lib/next_edit").LIMITS.idleMs = env.idleMs;     // the instance the extension loaded
    const app = new CarlEgidApp(fakeContext());
    app.client.fetchImpl = engine(calls, answer);
    const inline = new InlineCompletion(app);
    const next = inline.nextEdit;
    const lib = textDocument("/p/lib.py", "def area(width, height):\n    return width * height\n");
    const main = textDocument("/p/main.py", MAIN);
    env.fake.vscode.workspace.textDocuments.push(lib);
    env.documents.set(lib.uri.fsPath, lib).set(main.uri.fsPath, main).set("/p/other.py", textDocument("/p/other.py", "x = area(1)\n"));
    const asked = () => calls.filter((c) => c.path === "/api/editor/next-edit");
    const item = () => env.items.find((i) => i.id === "carlegid.nextEdit");

    // A keystroke: no text read, no request before the pause
    env.events.change.fire(edit(lib, LIB));
    assert.equal(lib.wholeReads, 0);
    assert.equal(asked().length, 0);
    await tick(80);
    assert.equal(asked().length, 1);
    assert.deepEqual(asked()[0].body, { root: "/p", path: "/p/lib.py", text: LIB, limit: N.LIMITS.targets });
    assert.equal(item().visible, true);
    assert.equal(item().text, "$(arrow-right) 2");
    assert.deepEqual(env.contexts.at(-1), ["carlegid.nextEditAvailable", true]);

    // The same version again (the editor focused back): from the cache, no request
    env.fake.vscode.window.activeTextEditor = { document: lib };
    env.events.active.fire({ document: lib });
    await tick(60);
    assert.equal(asked().length, 1);

    // A keystroke while the engine answers: the request in flight is aborted, the old places are hidden at once
    answer.delay = 200;
    env.events.change.fire(edit(lib, `${LIB}\n`));
    assert.equal(item().visible, false);
    await tick(60);
    assert.equal(asked().length, 2);
    env.events.change.fire(edit(lib, `${LIB}\n\n`));
    assert.equal(asked()[1].signal.aborted, true);
    answer.delay = 0;
    await tick(80);
    assert.equal(asked().length, 3);
    assert.equal(asked()[2].body.text, `${LIB}\n\n`);

    // The jump: the certain caller first, the cursor on the call
    await env.fake.commands.get("carlegid.nextEdit")();
    assert.deepEqual(env.shown.at(-1), { path: "/p/main.py", line: 3, character: 6 });

    // The caller fixed in the editor (not saved): the result is asked again, and the fixed line is skipped
    env.fake.vscode.workspace.textDocuments.push(main);
    const count = asked().length;
    env.events.change.fire(edit(main, MAIN.replace("area(2, 3)", "area(2, 3, 4)")));
    await env.fake.commands.get("carlegid.nextEdit")();
    assert.ok(asked().length > count, "the stale result was asked again before the jump");
    assert.deepEqual(env.shown.at(-1), { path: "/p/other.py", line: 0, character: 4 });

    // Nothing left: said so
    answer.body = () => ({ changes: [], targets: [], baseline: "commit" });
    env.events.save.fire(main);
    await env.fake.commands.get("carlegid.nextEdit")();
    assert.match(String(env.fake.messages.at(-1)[1]), /No place left to update/);
    assert.equal(item().visible, false);

    // Turned off: listeners and state gone
    inline.dispose();
    assert.equal(env.events.change.listeners.size, 0);
  });
});

test("next edit: the inline completion never waits for a pending next-edit request", async () => {
  const env = setup({ nextEdit: true, idleMs: 0 });
  const calls = [];
  await withFakeVscode(env.fake.vscode, async () => {
    const { CarlEgidApp } = require("../src/app");
    const { InlineCompletion } = require("../src/inline_completion");
    require("../lib/next_edit").LIMITS.idleMs = env.idleMs;     // the instance the extension loaded
    const app = new CarlEgidApp(fakeContext());
    app.client.fetchImpl = engine(calls, { delay: 400, body: () => ({ targets: TARGETS }) });
    const inline = new InlineCompletion(app);
    const lib = textDocument("/p/lib.py", "def area(width, height):\n    return 1\n");
    env.events.change.fire(edit(lib, `${LIB}x = area(`));
    const asked = () => calls.filter((c) => c.path === "/api/editor/next-edit").length;
    await until(() => asked() > 0);
    assert.equal(asked(), 1);
    const started = Date.now();
    const items = await inline.provideInlineCompletionItems(lib, new Position(2, 9), {}, cancellation());
    assert.equal(items[0].insertText, "a + b");
    assert.ok(Date.now() - started < 200, "answered before the next-edit request");
    inline.dispose();
  });
});

test("next edit results: per version, stale on a change of the file or of a caller, certain first round and round", () => {
  assert.equal(N.eligible("file", "/p/a.py"), true);
  assert.equal(N.eligible("file", "/p/a.md"), false);
  assert.equal(N.eligible("untitled", "/p/a.py"), false);
  assert.equal(N.eligible("file", "/p/a.ts", N.LIMITS.maxChars + 1), false);
  const results = new N.NextEditResults(2);
  results.put("file:///p/lib.py", 3, "/p/lib.py", { targets: TARGETS });
  assert.ok(results.fresh("file:///p/lib.py", 3));
  assert.equal(results.fresh("file:///p/lib.py", 4), null);
  assert.equal(results.current("file:///p/main.py").uri, "file:///p/lib.py");
  assert.equal(N.placeOf(N.NextEditResults.next(results.current(""))), "main.py:4");
  assert.equal(N.placeOf(N.NextEditResults.next(results.current(""))), "other.py:1");
  assert.equal(N.placeOf(N.NextEditResults.next(results.current(""))), "main.py:4");
  assert.deepEqual(results.invalidate("file:///p/main.py", "/p/main.py"), ["file:///p/lib.py"]);
  assert.equal(results.current(""), null);
  assert.equal(results.anyStale(), true);
  results.put("file:///p/a.py", 1, "/p/a.py", {});
  results.put("file:///p/b.py", 1, "/p/b.py", {});
  assert.equal(results.byUri.size, 2);                       // bounded
});

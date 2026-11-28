"use strict";

/**
 * IDE-parity features loaded under Node with the fake "vscode" module:
 *  - inline completion: debounce, cancellation aborts the request, cache, engine reasons, owner-only refusal;
 *  - @ mentions: the chat panel resolves them into context cards sent with /api/chat;
 *  - live diffs: a streamed edit tool call becomes a pending preview with editor decorations, cleared by its result;
 *  - plan -> act: the chat's plan_mode is followed, toggling it PATCHes the chat.
 * What these tests cannot show (ghost text rendering, the webview popup, decorations on screen) needs a real
 * VS Code window.
 */

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const os = require("os");
const path = require("path");
const { createFakeVscode, withFakeVscode, fakeContext } = require("./fake_vscode");

const tick = (ms = 10) => new Promise((resolve) => setTimeout(resolve, ms));

class Position { constructor(line, character) { this.line = line; this.character = character; } }
class Range {
  constructor(a, b, c, d) {
    if (a instanceof Position) { this.start = a; this.end = b; } else { this.start = new Position(a, b); this.end = new Position(c, d); }
  }
}
class InlineCompletionItem { constructor(insertText, range) { this.insertText = insertText; this.range = range; } }

function fakeFetch(routes, calls) {
  return async (url, options = {}) => {
    const { pathname } = new URL(url);
    const body = options.body ? JSON.parse(options.body) : undefined;
    calls.push({ method: options.method || "GET", path: pathname, body, signal: options.signal });
    for (const [pattern, reply] of routes) {
      if (!pathname.match(pattern)) continue;
      const result = await reply(body, options);
      const status = (result && result.httpStatus) || 200;
      const text = JSON.stringify(result && result.httpStatus ? result.body : result);
      return { ok: status < 300, status, statusText: "", json: async () => JSON.parse(text), text: async () => text };
    }
    return { ok: false, status: 404, statusText: "Not Found", json: async () => ({ detail: "Not Found" }), text: async () => "" };
  };
}

function textDocument(fsPath, text, languageId = "python") {
  const uri = { scheme: "file", fsPath, path: fsPath, toString: () => `file://${fsPath}` };
  const offsetAt = (position) => text.split("\n").slice(0, position.line).reduce((n, l) => n + l.length + 1, 0) + position.character;
  // As in VS Code: positionAt clamps to the document, getText(range) is the text of the range
  const positionAt = (offset) => {
    const before = text.slice(0, Math.max(0, Math.min(offset, text.length))).split("\n");
    return new Position(before.length - 1, before[before.length - 1].length);
  };
  const document = {
    uri, languageId, lineCount: text.split("\n").length, offsetAt, positionAt, wholeReads: 0,
    getText: (range) => {
      if (!range) { document.wholeReads += 1; return text; }
      return text.slice(offsetAt(range.start), offsetAt(range.end));
    },
  };
  return document;
}

function cancellation() {
  const listeners = [];
  return {
    isCancellationRequested: false,
    onCancellationRequested(listener) { listeners.push(listener); return { dispose() {} }; },
    cancel() { this.isCancellationRequested = true; listeners.forEach((l) => l()); },
  };
}

function setup(fake) {
  Object.assign(fake.vscode, { Position, Range, InlineCompletionItem });
  fake.vscode.workspace.asRelativePath = (uri) => path.basename(uri.fsPath || String(uri));
  fake.vscode.Uri = {
    file: (p) => ({ scheme: "file", fsPath: p, path: p, with(change) { return { ...this, ...change }; }, toString: () => `file://${p}` }),
    joinPath: (base, ...parts) => ({ fsPath: path.join(base.fsPath, ...parts) }),
  };
}

// ------------------------------------------------------------------ inline completion
test("inline completion: debounced request, cancellation aborts it, cache and engine reasons", async () => {
  const fake = createFakeVscode({ settings: { "completion.debounceMs": 5 } });
  setup(fake);
  const calls = [];
  let answer = { completion: "a + b", model: "coder:1.5b", reason: "ok" };
  const fetchImpl = fakeFetch([
    [/^\/api\/editor\/capabilities$/, () => ({ api: 3, features: ["complete"] })],
    [/^\/api\/editor\/complete\/status$/, () => ({ available: true, model: "coder:1.5b", reason: "ok" })],
    [/^\/api\/editor\/complete$/, async (body, options) => {
      if (body.prefix.endsWith("slow")) {
        await new Promise((resolve, reject) => {
          const timer = setTimeout(resolve, 500);
          options.signal.addEventListener("abort", () => { clearTimeout(timer); reject(Object.assign(new Error("aborted"), { name: "AbortError" })); });
        });
      }
      return answer;
    }],
  ], calls);
  await withFakeVscode(fake.vscode, async () => {
    const { CarlEgidApp } = require("../src/app");
    const { InlineCompletion } = require("../src/inline_completion");
    const app = new CarlEgidApp(fakeContext());
    app.client.fetchImpl = fetchImpl;
    const inline = new InlineCompletion(app);
    await tick();
    assert.equal(inline.state.model, "coder:1.5b");

    const document = textDocument("/p/app.py", "def add(a, b):\n    return \n");
    const position = new Position(1, 11);
    const items = await inline.provideInlineCompletionItems(document, position, {}, cancellation());
    assert.equal(items[0].insertText, "a + b");
    const request = calls.find((c) => c.path === "/api/editor/complete");
    assert.deepEqual([request.body.prefix, request.body.suffix, request.body.language], ["def add(a, b):\n    return ", "\n", "python"]);

    // Same position again: from the cache, no request
    const before = calls.length;
    assert.equal((await inline.provideInlineCompletionItems(document, position, {}, cancellation()))[0].insertText, "a + b");
    assert.equal(calls.length, before);

    // A large file: only the text around the cursor is read, and the window is the one of the whole text
    const big = `${"first = 1\n".repeat(800)}value = \n${"after = 2\n".repeat(300)}`;
    const bigDocument = textDocument("/p/big.py", big);
    const bigPosition = new Position(800, 8);
    await inline.provideInlineCompletionItems(bigDocument, bigPosition, {}, cancellation());
    const bigRequest = calls.filter((c) => c.path === "/api/editor/complete").pop();
    const expected = require("../lib/completion").windowAround(big, bigDocument.offsetAt(bigPosition));
    assert.deepEqual([bigRequest.body.prefix, bigRequest.body.suffix], [expected.prefix, expected.suffix]);
    assert.equal(bigDocument.wholeReads, 0);
    assert.equal(document.wholeReads, 0);

    // A keystroke cancels the request in flight: the fetch is aborted, nothing is shown
    const slow = textDocument("/p/app.py", "x = slow\n");
    const token = cancellation();
    const pending = inline.provideInlineCompletionItems(slow, new Position(0, 8), {}, token);
    await tick(30);
    token.cancel();
    assert.equal(await pending, undefined);
    assert.equal(calls.at(-1).signal.aborted, true);

    // Cancelled during the debounce: no request at all
    const early = cancellation();
    const skipped = inline.provideInlineCompletionItems(textDocument("/p/b.py", "y = \n"), new Position(0, 4), {}, early);
    early.cancel();
    const count = calls.length;
    assert.equal(await skipped, undefined);
    assert.equal(calls.length, count);

    // The engine pauses completion (it would evict the main model): shown, and not asked again for a while
    answer = { completion: "", model: null, reason: "would_evict" };
    assert.equal(await inline.provideInlineCompletionItems(textDocument("/p/c.py", "z = \n"), new Position(0, 4), {}, cancellation()), undefined);
    assert.equal(inline.state.reason, "would_evict");
    const after = calls.length;
    await inline.provideInlineCompletionItems(textDocument("/p/d.py", "w = \n"), new Position(0, 4), {}, cancellation());
    assert.equal(calls.length, after);
    inline.dispose();
  });
});

test("inline completion: an engine refusing the request (not the owner's computer) turns it off quietly", async () => {
  const fake = createFakeVscode({ settings: { "completion.debounceMs": 0 } });
  setup(fake);
  const calls = [];
  const fetchImpl = fakeFetch([
    [/^\/api\/editor\/capabilities$/, () => ({ httpStatus: 403, body: { detail: "This feature is reserved for the owner of CarlEgid" } })],
  ], calls);
  await withFakeVscode(fake.vscode, async () => {
    const { CarlEgidApp } = require("../src/app");
    const { InlineCompletion } = require("../src/inline_completion");
    const app = new CarlEgidApp(fakeContext());
    app.client.fetchImpl = fetchImpl;
    const inline = new InlineCompletion(app);
    await inline.refreshStatus();
    assert.equal(inline.state.available, false);
    // Toggle off (the command): no request at all afterwards
    await inline.toggle();
    assert.equal(inline.enabled, false);
    const count = calls.length;
    assert.equal(await inline.provideInlineCompletionItems(textDocument("/p/a.py", "x = \n"), new Position(0, 4), {}, cancellation()), undefined);
    assert.equal(calls.length, count);
    inline.dispose();
  });
});

// ------------------------------------------------------------------ @ mentions
test("@ mentions: resolved into capped context cards sent with the message", async () => {
  const fake = createFakeVscode({ settings: { shareContext: false } });
  setup(fake);
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "carlegid-mentions-"));
  fs.mkdirSync(path.join(root, "src"));
  fs.writeFileSync(path.join(root, "src", "app.py"), "def main():\n    pass\n");
  fake.vscode.workspace.fs = { readFile: async (uri) => fs.readFileSync(uri.fsPath) };
  fake.vscode.workspace.findFiles = async () => [{ fsPath: path.join(root, "src", "app.py") }, { fsPath: path.join(root, "README.md") }];
  fake.vscode.workspace.asRelativePath = (uri) => path.relative(root, uri.fsPath || String(uri));
  fake.vscode.languages.getDiagnostics = () => [[{ fsPath: path.join(root, "src", "app.py") },
    [{ range: { start: { line: 1 } }, severity: 0, message: "undefined name", source: "pyright" }]]];
  const calls = [];
  const fetchImpl = fakeFetch([
    [/^\/api\/conversations$/, () => ({ id: "c1" })],
    [/^\/api\/conversations\/c1$/, (body) => ({ id: "c1", ...body })],
    [/^\/api\/chat$/, () => ({ ok: true })],
  ], calls);
  await withFakeVscode(fake.vscode, async () => {
    const { CarlEgidApp } = require("../src/app");
    const { ChatPanel } = require("../src/chat_panel");
    const { MentionResolver } = require("../src/mentions");
    const app = new CarlEgidApp(fakeContext());
    app.client.fetchImpl = fetchImpl;
    app.client.streamChat = async (body) => { calls.push({ path: "/api/chat", body }); };
    app.workspaceFolder = () => root;
    const mentions = new MentionResolver(app);
    const panel = new ChatPanel(app, { mentions });
    const posted = [];
    panel.post = (message) => posted.push(message);
    const users = [];
    app.on("user", (data) => users.push(data));

    // Completion list of the input
    await panel.onMessage({ type: "mentionQuery", kind: "file", query: "app", seq: 3 });
    assert.deepEqual(posted.at(-1), { type: "mentionItems", seq: 3, items: [{ label: "app.py", detail: "src/app.py", insert: "@file:src/app.py" }] });
    await panel.onMessage({ type: "mentionQuery", kind: "folder", query: "", seq: 4 });
    assert.equal(posted.at(-1).items[0].insert, "@folder:src");

    await panel.onMessage({ type: "send", text: "fix @file:src/app.py using @problems and @file:missing.py" });
    while (app.busy) await tick();
    const chat = calls.find((c) => c.path === "/api/chat");
    assert.deepEqual(chat.body.cards.map((c) => [c.kind, c.mention, c.label]), [["context", "file", "src/app.py"], ["context", "problems", ""]]);
    assert.equal(chat.body.cards[0].text, "def main():\n    pass\n");
    assert.match(chat.body.cards[1].text, /src\/app\.py:2 \[error\] undefined name \(pyright\)/);
    assert.equal(chat.body.message, "fix @file:src/app.py using @problems and @file:missing.py");
    assert.ok(posted.some((m) => m.type === "notice" && m.text.includes("@file:missing.py")));
    assert.deepEqual(users[0].mentions, ["@file src/app.py", "@problems"]);
    panel.dispose();
  });
  fs.rmSync(root, { recursive: true, force: true });
});

// ------------------------------------------------------------------ live diffs
test("live diff: a streamed edit becomes a pending preview with decorations, its result hands over to the review", async () => {
  const fake = createFakeVscode();
  setup(fake);
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "carlegid-live-"));
  const file = path.join(root, "app.py");
  fs.writeFileSync(file, "def add(a, b):\n    return a + b\n");
  const decorations = [];
  const document = textDocument(file, fs.readFileSync(file, "utf8"));
  fake.vscode.window.visibleTextEditors = [{ document, setDecorations: (type, ranges) => decorations.push(ranges) }];
  await withFakeVscode(fake.vscode, async () => {
    const { CarlEgidApp } = require("../src/app");
    const { LiveDiffController } = require("../src/live_diff");
    const app = new CarlEgidApp(fakeContext());
    app.workspaceFolder = () => root;
    const review = { refreshed: 0, opened: [], async refresh() { this.refreshed += 1; }, async openDiff(p) { this.opened.push(p); } };
    const live = new LiveDiffController(app, review);
    app.handleEvent({ type: "tool_call", call_id: "k1", name: "edit_file", arguments: { path: "app.py", old_text: "a + b", new_text: "b + a" } });
    const entry = live.pending.get(path.resolve(file));
    assert.equal(entry.proposed, "def add(a, b):\n    return b + a\n");
    assert.equal(entry.hunks.length, 1);
    const lenses = live.provideCodeLenses(document);
    assert.equal(lenses.length, 2);
    const lastRemoved = decorations.at(-2);
    const lastAdded = decorations.at(-1);
    assert.equal(lastRemoved.length, 1);
    assert.equal(lastAdded[0].renderOptions.after.contentText, "⟶ return b + a");
    // Live diff editor opened by the user: when the tool has written, the review diff (editable) replaces it
    entry.opened = true;
    app.handleEvent({ type: "tool_result", call_id: "k1", name: "edit_file", ok: true });
    await tick();
    assert.equal(live.pending.size, 0);
    assert.deepEqual(review.opened, [path.resolve(file)]);
    assert.deepEqual(decorations.at(-1), []);
    // Not previewable (ambiguous fragment) or another tool: nothing pending
    app.handleEvent({ type: "tool_call", call_id: "k2", name: "edit_file", arguments: { path: "app.py", old_text: "zzz", new_text: "y" } });
    app.handleEvent({ type: "tool_call", call_id: "k3", name: "run_shell", arguments: { command: "ls" } });
    assert.equal(live.pending.size, 0);
    live.dispose();
  });
  fs.rmSync(root, { recursive: true, force: true });
});

// ------------------------------------------------------------------ plan -> act
test("plan mode follows the chat and the toggle remembers it on the chat", async () => {
  const fake = createFakeVscode();
  setup(fake);
  const calls = [];
  const fetchImpl = fakeFetch([
    [/^\/api\/conversations\/c1$/, (body) => (body ? { id: "c1", ...body } : { id: "c1", plan_mode: true, messages: [
      { id: "u1", role: "user", content: "add login", attachments: [{ id: "x", kind: "context", mention: "file", label: "a.py", text: "x" }] },
      { id: "a1", role: "assistant", content: "Plan", attachments: [{ id: "p1", kind: "plan", message_id: "a1", text: "1. a", status: "pending" }] }] })],
  ], calls);
  await withFakeVscode(fake.vscode, async () => {
    const { CarlEgidApp } = require("../src/app");
    const { ChatPanel } = require("../src/chat_panel");
    const context = fakeContext();
    context.state.set("carlegid.conversationId", "c1");
    const app = new CarlEgidApp(context);
    app.client.fetchImpl = fetchImpl;
    const panel = new ChatPanel(app, {});
    panel.panel = { webview: { postMessage() {} }, visible: true, dispose() {} };
    panel.ready = true;
    const posted = [];
    panel.post = (message) => posted.push(message);
    assert.equal(app.options().planMode, false);
    await panel.loadHistory();
    assert.equal(app.options().planMode, true);                       // set in the web interface: followed here
    assert.ok(posted.some((m) => m.type === "options" && m.options.planMode === true));
    const history = posted.find((m) => m.type === "history");
    assert.deepEqual(history.messages[0].mentions, ["@file a.py"]);

    // "Plan first" unticked in the panel (act mode): the chat is PATCHed
    await panel.onMessage({ type: "options", options: { planMode: false } });
    assert.deepEqual(calls.at(-1), { method: "PATCH", path: "/api/conversations/c1", body: { plan_mode: false }, signal: undefined });
    assert.equal(app.options().planMode, false);
    await app.setPlanMode(true);
    assert.deepEqual(calls.at(-1).body, { plan_mode: true });
    panel.dispose();
  });
});

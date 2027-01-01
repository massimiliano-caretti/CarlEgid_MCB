"use strict";

// "/" commands of the chat panel that mirror the web interface's dialogs (src/chat_commands.js): /rename, /fork,
// /resume, /context, /rewind and the browser dialogs; the webview passes the text after the name as the argument.

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const path = require("path");
const { createFakeVscode, withFakeVscode } = require("./fake_vscode");

const t = (text, params) => String(text).replace(/\{(\w+)\}/g, (_, k) => String(params?.[k]));

function fakeApp(responses, extra = {}) {
  const requests = [];
  return {
    requests,
    conversationId: "c1", busy: false, t,
    interfaceUrl: (p) => `http://127.0.0.1:8781${p}`,
    setConversation: async (id) => { requests.push(["setConversation", id]); },
    client: {
      request: async (url, options = {}) => {
        requests.push([options.method || "GET", url, options.body]);
        const handler = responses[`${options.method || "GET"} ${url}`];
        return typeof handler === "function" ? handler(options.body) : handler;
      },
    },
    ...extra,
  };
}

test("/rename with a name renames at once; alone it asks with the current name", async () => {
  const fake = createFakeVscode();
  let asked = null;
  fake.vscode.window.showInputBox = async (options) => { asked = options; return "  Kitchen   budget "; };
  await withFakeVscode(fake.vscode, async () => {
    const { ChatCommands } = require("../src/chat_commands");
    const posted = [];
    const app = fakeApp({ "GET /api/conversations/c1": { id: "c1", title: "Old name" }, "PATCH /api/conversations/c1": {} });
    const commands = new ChatCommands(app, { post: (m) => posted.push(m) });
    await commands.run("rename", "Budget 2026");
    assert.deepEqual(app.requests.at(-1), ["PATCH", "/api/conversations/c1", { title: "Budget 2026" }]);
    await commands.run("rename", "");
    assert.equal(asked.value, "Old name");
    assert.deepEqual(app.requests.at(-1), ["PATCH", "/api/conversations/c1", { title: "Kitchen budget" }]);
    assert.deepEqual(posted.map((m) => m.title), ["Budget 2026", "Kitchen budget"]);
  });
});

test("/rename in a new chat before its first message keeps the name for the chat it creates", async () => {
  // the owner, 2026-11-21: "/rename" in a new chat only said "Send a message first" (the web chat keeps the name)
  const fake = createFakeVscode();
  const infos = [];
  fake.vscode.window.showInformationMessage = async (text) => { infos.push(text); };
  await withFakeVscode(fake.vscode, async () => {
    const { ChatCommands } = require("../src/chat_commands");
    const posted = [];
    const app = fakeApp({}, { conversationId: null });
    const commands = new ChatCommands(app, { post: (m) => posted.push(m) });
    assert.equal(await commands.run("rename", "  GARDEN   APP "), "GARDEN APP");
    assert.equal(app.pendingTitle, "GARDEN APP");
    assert.deepEqual(app.requests, []);                                  // no chat yet: nothing sent to the engine
    assert.deepEqual(posted, [{ type: "title", title: "GARDEN APP" }]);
    assert.ok(infos.at(-1).includes("GARDEN APP"));
  });
});

test("the chat created at the first message takes the pending name", () => {
  const source = fs.readFileSync(path.join(__dirname, "..", "src", "app.js"), "utf8");
  const create = source.slice(source.indexOf("async ensureConversation"), source.indexOf("async bindFolder"));
  assert.match(create, /\.\.\.\(title \? \{ title \} : \{\}\)/);
  assert.match(create, /this\.pendingTitle = null/);
  assert.match(source, /if \(!id\) this\.pendingTitle = null/);
});

test("/fork continues from the last answer and opens the new chat; /resume prefers an interrupted chat", async () => {
  const fake = createFakeVscode();
  await withFakeVscode(fake.vscode, async () => {
    const { ChatCommands } = require("../src/chat_commands");
    let shown = 0;
    const app = fakeApp({
      "GET /api/conversations/c1": { id: "c1", messages: [{ id: "u1", role: "user" }, { id: "a1", role: "assistant" }, { id: "u2", role: "user" }] },
      "POST /api/conversations/c1/fork": (body) => ({ id: "c2", body }),
      "GET /api/conversations": [{ id: "x", interrupted: false }, { id: "c9", interrupted: true, title: "Cut" }],
    });
    const commands = new ChatCommands(app, { post() {}, showConversations: () => { shown += 1; } });
    const fork = await commands.run("fork", "");
    assert.deepEqual(fork.body, { message_id: "a1", title: null });
    assert.deepEqual(app.requests.find((r) => r[0] === "setConversation"), ["setConversation", "c2"]);
    assert.equal(await commands.run("resume"), "c9");
    assert.equal(shown, 0);
  });
});

test("/context renders the parts; the browser dialogs open the web interface on the chat", async () => {
  const fake = createFakeVscode();
  const opened = [];
  const documents = [];
  fake.vscode.env.openExternal = async (uri) => { opened.push(String(uri)); return true; };
  fake.vscode.Uri = { parse: (value) => value };
  fake.vscode.workspace.openTextDocument = async (options) => { documents.push(options); return options; };
  fake.vscode.window.showTextDocument = async () => undefined;
  await withFakeVscode(fake.vscode, async () => {
    const { ChatCommands, contextMarkdown } = require("../src/chat_commands");
    const data = { available: true, model: "qwen", num_ctx: 1000, total: 600, free: 400,
      parts: [{ id: "system", tokens: 300 }, { id: "tools", tokens: 200 }, { id: "conversation", tokens: 100 }] };
    // app.openInterface (src/app.js): the one way to the browser (with the local sign-in code when asked: open_interface.test.js)
    const app = fakeApp({ "GET /api/conversations/c1/context": data },
      { openInterface: async (route) => fake.vscode.env.openExternal(fake.vscode.Uri.parse(`http://127.0.0.1:8781/#${route}`)) });
    const commands = new ChatCommands(app, { post() {} });
    await commands.run("context");
    assert.match(documents[0].content, /\| System prompt \| 300 \| 30% \|/);
    assert.match(documents[0].content, /\| Tool definitions \| 200 \| 20% \|/);
    assert.match(contextMarkdown({ available: false, conversation: 50, messages: 2 }, t), /about 50 tokens \(2 messages\)/);
    await commands.run("stats");
    await commands.run("permissions");
    assert.deepEqual(opened, ["http://127.0.0.1:8781/#/c/c1/command/stats", "http://127.0.0.1:8781/#/c/c1/command/permissions"]);
    await commands.run("board");                                               // PC-7.1: sessions and projects
    assert.equal(opened.at(-1), "http://127.0.0.1:8781/#/board");
    assert.equal(await commands.run("not-a-command"), undefined);
  });
});

test("/rewind undoes the chosen turn through the confirmed undo; the webview passes the argument", async () => {
  const fake = createFakeVscode();
  fake.vscode.window.showQuickPick = async (items) => items[0];
  await withFakeVscode(fake.vscode, async () => {
    const { ChatCommands } = require("../src/chat_commands");
    const undone = [];
    const app = fakeApp({ "GET /api/conversations/c1/checkpoints": [{ id: 3, label: "one", files: ["/a/x.py"] },
      { id: 5, label: "two", files: ["/a/y.py"] }] });
    const commands = new ChatCommands(app, { post() {}, undoTurn: (id) => undone.push(id) });
    await commands.run("rewind");
    assert.deepEqual(undone, [5]);                                             // the latest turn first in the list
  });
  const webview = require("../lib/webview_scripts").CHAT_SCRIPTS.map((name) => fs.readFileSync(path.join(__dirname, "..", "media", name), "utf8")).join("\n");
  const names = ["rename", "fork", "resume", "rewind", "export", "context", "status", "doctor", "stats", "hooks",
    "permissions", "review", "board"];
  for (const name of names) {
    assert.ok(webview.includes(`name: "${name}"`), name);
  }
  assert.ok(webview.includes("found.run(text.slice(1 + name.length).trim())"));
  const panel = fs.readFileSync(path.join(__dirname, "..", "src", "chat_panel.js"), "utf8");
  assert.ok(panel.includes('case "chatCommand":'));
});

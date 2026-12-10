"use strict";

// The chat's skills and file commands in the "/" menu of the chat panel: the extension fetches the list
// (src/chat_commands.js "list-commands" -> GET /api/conversations/{id}/commands) and posts it to the webview, whose
// menu (media/chat_popups.js) lists them after the built-in commands; typed with Enter they go to the engine as a
// normal message ("/frontend:test unit"), chosen in the menu they write "/name " in the box.

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const { createFakeVscode, withFakeVscode } = require("./fake_vscode");
const { CHAT_SCRIPTS } = require("../lib/webview_scripts");

const ROOT = path.join(__dirname, "..");
const t = (text) => String(text);

test("list-commands fetches the chat's list and posts it to the webview; errors give an empty list", async () => {
  const fake = createFakeVscode();
  await withFakeVscode(fake.vscode, async () => {
    const { ChatCommands } = require("../src/chat_commands");
    const posted = [];
    const requests = [];
    const items = [{ name: "frontend:test", kind: "command", description: "Run the frontend tests" }];
    const app = {
      conversationId: "c1", t,
      client: { request: async (url) => { requests.push(url); if (url.includes("c1")) return { commands: items, warnings: [] }; throw new Error("403"); } },
    };
    const commands = new ChatCommands(app, { post: (message) => posted.push(message) });
    assert.deepEqual(await commands.run("list-commands"), items);
    assert.deepEqual(requests, ["/api/conversations/c1/commands"]);
    assert.deepEqual(posted, [{ type: "fileCommands", items }]);
    app.conversationId = "c2";
    assert.deepEqual(await commands.run("list-commands"), []);
    assert.deepEqual(posted.at(-1), { type: "fileCommands", items: [] });
    app.conversationId = null;
    await commands.run("list-commands");
    assert.equal(requests.length, 2);                                       // no chat yet: nothing asked
  });
});

function webview() {
  const posted = [];
  const fakeNode = (extra = {}) => ({ addEventListener() {}, querySelector: () => null, querySelectorAll: () => [], ...extra });
  const input = fakeNode({ value: "", setSelectionRange() {}, focus() {} });
  const nodes = { header: fakeNode(), log: fakeNode(), activity: fakeNode(), prompt: fakeNode(), composer: fakeNode(), input };
  const document = fakeNode({ getElementById: (id) => nodes[id] || null });
  const window = fakeNode({ CarlEgidRender: { fill: (text) => text }, CarlEgidMentions: {}, CarlEgidToolRows: {}, CarlEgidIcons: {} });
  const context = vm.createContext({ window, document, Date, acquireVsCodeApi: () => ({ postMessage: (m) => posted.push(m) }) });
  for (const name of CHAT_SCRIPTS) vm.runInContext(fs.readFileSync(path.join(ROOT, "media", name), "utf8"), context, { filename: name });
  return { run: (code) => vm.runInContext(code, context), posted, input };
}

test("the webview lists the file commands after the built-ins and lets the engine run them", () => {
  const view = webview();
  view.run(`setFileCommands([
    { name: "frontend:test", kind: "command", description: "Run the frontend tests" },
    { name: "rename", kind: "command", description: "A file command named like a built-in" },
    { name: "release-notes", kind: "skill", description: "" }])`);
  const names = view.run("slashCommands().map((item) => item.name)");
  assert.ok(names.indexOf("frontend:test") > names.indexOf("goal"));
  assert.equal(names.filter((name) => name === "rename").length, 1);       // the built-in /rename wins
  assert.equal(view.run(`slashCommands().find((item) => item.name === "release-notes").description`), "Skill of the project");
  assert.equal(view.run(`runSlash("/frontend:test unit")`), false);        // sent as a message: the engine runs it
  assert.equal(view.run(`runSlash("/rename Budget")`), true);
  const plain = (value) => JSON.parse(JSON.stringify(value));             // objects of the webview's realm
  assert.deepEqual(plain(view.posted.at(-1)), { type: "chatCommand", name: "rename", argument: "Budget" });
  view.run(`slashCommands().find((item) => item.name === "frontend:test").run()`);
  assert.equal(view.input.value, "/frontend:test ");
  const before = view.posted.length;
  view.run("askFileCommands(true)");
  assert.deepEqual(plain(view.posted.slice(before)), [{ type: "chatCommand", name: "list-commands", argument: "" }]);
  view.run("askFileCommands()");                                            // asked a moment ago: not again
  assert.equal(view.posted.length, before + 1);
});

test("a chat's own command named board takes /board; the agents board stays at /agents-board", () => {
  const view = webview();
  const boards = () => JSON.parse(JSON.stringify(view.run(
    "slashCommands().filter((item) => item.name.endsWith('board')).map((item) => [item.name, Boolean(item.passThrough)])")));
  assert.deepEqual(boards(), [["board", false], ["agents-board", false]]);
  view.run(`setFileCommands([{ name: "board", kind: "skill", description: "The project's own board" }])`);
  assert.deepEqual(boards(), [["agents-board", false], ["board", true]]);
  assert.equal(view.run(`runSlash("/board today")`), false);               // sent to the engine: the skill runs
  assert.equal(view.run(`runSlash("/agents-board")`), true);
  assert.deepEqual(JSON.parse(JSON.stringify(view.posted.at(-1))), { type: "chatCommand", name: "board", argument: "" });
});

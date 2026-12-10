"use strict";
// Chat spaces (the owner, 2026-11-21): VS Code talks only to CarlEgid.SYSTEM. Every message of its chat starts with
// the speaker's label, "CarlEgid.SYSTEM:" for the answers and the account's "First.Last:" for the user's own
// messages (lib/speaker_label.js, a byte-identical copy of the browser's interface/js/utils/speaker_label.js).
// Drawn only: never in the copied text. An engine that names no interlocutor (chat spaces off, older): no label.

const test = require("node:test");
const assert = require("node:assert/strict");
const Labels = require("../lib/speaker_label");
const { WEBVIEW_SCRIPTS } = require("../lib/webview_scripts");
const { loadWebview } = require("./support_webview");
const { createFakeVscode, withFakeVscode, fakeContext } = require("./fake_vscode");

const CarlEgid = { interlocutor: { id: "carlegid", label: "CarlEgid.SYSTEM" }, user_label: "First.Last" };
const HISTORY = [
  { id: "u1", role: "user", content: "fix the parser", created_at: "2026-11-21T09:00:00Z" },
  { id: "a1", role: "assistant", content: "done", created_at: "2026-11-21T09:01:00Z" },
];
// an answer keeps its label inside the body column right of CarlEgid's face (.assistant-body)
const column = (node) => node.children.find((child) => child.classes.has("assistant-body")) || node;
const speakerLines = (node) => column(node).children.filter((child) => child.classes.has("speaker-label"));
const messages = (chat, kind) => chat.log.children.filter((node) => node.classes.has("message") && node.classes.has(kind));

test("the labels from the conversation's fields; none without an interlocutor", () => {
  assert.deepEqual(Labels.chatLabels(CarlEgid), { assistant: "CarlEgid.SYSTEM", user: "First.Last" });
  assert.equal(Labels.chatLabels({ id: "c1" }), null, "chat spaces off or an older engine");
  assert.equal(Labels.chatLabels({ interlocutor: { id: "carlegid", label: "  " } }), null);
  assert.deepEqual(Labels.chatLabels({ interlocutor: { label: "CarlEgid.SYSTEM" } }), { assistant: "CarlEgid.SYSTEM", user: "" });
  assert.equal(Labels.labelText("CarlEgid.SYSTEM"), "CarlEgid.SYSTEM:");
  assert.equal(Labels.labelText(""), "");
  const labels = Labels.chatLabels(CarlEgid);
  assert.equal(Labels.assistantLabel(labels, null), "CarlEgid.SYSTEM");
  assert.equal(Labels.assistantLabel(labels, { name: "First", label: "First.Last" }), "First.Last", "a group chat's speaker");
  assert.equal(Labels.assistantLabel(labels, { name: "First" }), "First");
  assert.equal(Labels.assistantLabel(null, { name: "First" }), "", "no labels: none");
});

test("the webview loads the shared module before its chat scripts", () => {
  const names = WEBVIEW_SCRIPTS.map(([folder, name]) => `${folder}/${name}`);
  assert.ok(names.indexOf("lib/speaker_label.js") >= 0 && names.indexOf("lib/speaker_label.js") < names.indexOf("media/chat_base.js"));
});

test("a stored chat with labels: the user's and CarlEgid.SYSTEM's before every message, never copied", () => {
  const chat = loadWebview();
  chat.post({ type: "history", conversationId: "c1", messages: HISTORY, labels: Labels.chatLabels(CarlEgid) });
  const [user] = messages(chat, "user");
  const [answer] = messages(chat, "assistant");
  assert.deepEqual(speakerLines(user).map((node) => node.textContent), ["First.Last:"]);
  assert.deepEqual(speakerLines(answer).map((node) => node.textContent), ["CarlEgid.SYSTEM:"]);
  assert.equal(column(answer).children.indexOf(speakerLines(answer)[0]), 0, "above the answer");
  user.children.find((node) => node.classes.has("copy")).click();
  answer.children.find((node) => node.classes.has("copy")).click();
  const copied = chat.posted.filter((message) => message.type === "copy").map((message) => message.text);
  assert.deepEqual(copied, ["fix the parser", "done"]);
});

test("live turns keep the labels; a message from another chat has no user label", () => {
  const chat = loadWebview();
  chat.post({ type: "history", conversationId: "c1", messages: [], labels: Labels.chatLabels(CarlEgid) });
  chat.post({ type: "user", text: "and now the tests" });
  assert.deepEqual(messages(chat, "user").map((node) => speakerLines(node).length), [1]);
  assert.deepEqual(messages(chat, "assistant").map((node) => speakerLines(node)[0].textContent), ["CarlEgid.SYSTEM:"]);
  chat.post({ type: "history", conversationId: "c1", messages: [{ id: "u2", role: "user", content: "[Message from another CarlEgid chat]\nhello",
    attachments: [{ kind: "chat_message", from_title: "other" }] }], labels: Labels.chatLabels(CarlEgid) });
  assert.equal(speakerLines(messages(chat, "user")[0]).length, 0);
});

test("no labels from the engine: the chat is drawn as before", () => {
  const chat = loadWebview();
  chat.post({ type: "history", conversationId: "c1", messages: HISTORY });
  chat.post({ type: "user", text: "again" });
  const all = chat.log.children.filter((node) => node.classes.has("message"));
  assert.ok(all.length >= 3);
  assert.ok(all.every((node) => speakerLines(node).length === 0));
});

test("a new chat of VS Code is created with CarlEgid.SYSTEM as its interlocutor", async () => {
  const fake = createFakeVscode({ settings: { shareContext: false } });
  await withFakeVscode(fake.vscode, async () => {
    const { CarlEgidApp } = require("../src/app");
    const app = new CarlEgidApp(fakeContext());
    const asked = [];
    app.client.fetchImpl = async (url, options = {}) => {
      asked.push({ line: `${options.method || "GET"} ${new URL(url).pathname}`, body: options.body ? JSON.parse(options.body) : null });
      const text = JSON.stringify({ id: "new1", ...CarlEgid });
      return { ok: true, status: 200, statusText: "", json: async () => JSON.parse(text), text: async () => text };
    };
    assert.equal(await app.ensureConversation(), "new1");
    const created = asked.find((entry) => entry.line === "POST /api/conversations");
    assert.equal(created.body.interlocutor, "carlegid");
  });
});

test("the panel sends the chat's labels with its history, and the last ones with a new chat", async () => {
  const fake = createFakeVscode();
  await withFakeVscode(fake.vscode, async () => {
    const { ChatPanel } = require("../src/chat_panel");
    const replies = { "/api/conversations/c1": { id: "c1", messages: HISTORY, ...CarlEgid }, "/api/conversations/c2": { id: "c2", messages: [] } };
    const app = { conversationId: "c1", context: fakeContext(), attachments: [], on: () => ({ dispose() {} }),
      t: (text) => text, options: () => ({ planMode: false }), setOptions: async (o) => o, workspaceFolder: () => "",
      permissionMode: () => "ask", client: { has: async () => true, request: async (path) => replies[path] },
      conversation(id) { return this.client.request(`/api/conversations/${id}`); } };   // src/app.js
    const panel = new ChatPanel(app, {});
    const posted = [];
    panel.panel = { webview: { postMessage: (m) => posted.push(m) }, visible: true };
    panel.ready = true;
    await panel.loadHistory();
    app.conversationId = null;
    await panel.loadHistory();
    app.conversationId = "c2";
    await panel.loadHistory();
    const labels = posted.filter((m) => m.type === "history").map((m) => m.labels);
    assert.deepEqual(labels, [Labels.chatLabels(CarlEgid), Labels.chatLabels(CarlEgid), null]);
  });
});

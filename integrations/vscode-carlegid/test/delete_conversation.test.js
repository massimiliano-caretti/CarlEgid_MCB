"use strict";

// The trash button beside each chat of the history menu (the owner, 2026-11-20: "serve un bottone per cancellare le
// chat qui dentro il plugin"): the webview posts "deleteConversation"; the panel asks a modal confirmation, then
// DELETE /api/conversations/{id} keeping the chat's worktree and recordings, and shows the list again. The open chat
// deleted = a new empty one; nothing is deleted without the confirmation or while CarlEgid answers in it.

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const path = require("path");
const { createFakeVscode, withFakeVscode, fakeContext } = require("./fake_vscode");

const ROOT = path.join(__dirname, "..");

test("the history menu draws a trash button per chat that posts deleteConversation", () => {
  const source = fs.readFileSync(path.join(ROOT, "media", "chat_base.js"), "utf8");
  assert.match(source, /iconButton\("trash", t\("Delete chat"\)/);
  assert.match(source, /type: "deleteConversation", id: item\.id/);
});

async function run({ busy = false, answer, id = "c2" }) {
  const fake = createFakeVscode();
  const asked = [];
  fake.vscode.window.showWarningMessage = (...args) => { asked.push(args); return Promise.resolve(answer); };
  const requests = [];
  let opened = "unchanged";
  let result;
  await withFakeVscode(fake.vscode, async () => {
    const { ChatPanel } = require("../src/chat_panel");
    const app = {
      conversationId: "c1", busy, context: fakeContext(), attachments: [],
      t: (text, params) => (params ? text.replace(/\{(\w+)\}/g, (_, k) => String(params[k])) : text),
      on: () => ({ dispose() {} }), emit() {}, options: () => ({}), setOptions: async (o) => o,
      setConversation: async (value) => { opened = value; }, workspaceFolder: () => "",
      client: { has: async () => true, request: async (url, options = {}) => {
        requests.push([options.method || "GET", url]);
        return url === "/api/conversations" ? [{ id: "c1", title: "One" }] : { deleted: true };
      } },
    };
    const panel = new ChatPanel(app, {});
    const posted = [];
    panel.panel = { webview: { postMessage: (m) => posted.push(m) }, visible: true };
    panel.ready = true;
    await panel.onMessage({ type: "deleteConversation", id, title: "Old chat" });
    result = { asked, requests, posted, opened };
  });
  return result;
}

test("confirmed: DELETE keeping what is attached, then the list again", async () => {
  const { asked, requests, posted, opened } = await run({ answer: "Delete" });
  assert.equal(asked.length, 1);
  assert.equal(asked[0][0], "Delete the chat \"Old chat\"? Its messages cannot be recovered.");
  assert.equal(asked[0][1].modal, true);
  assert.deepEqual(requests[0], ["DELETE", "/api/conversations/c2?worktree=keep&recordings=keep"]);
  assert.equal(opened, "unchanged");
  assert.ok(posted.some((m) => m.type === "conversations" && m.items.length === 1));
});

test("the open chat deleted: a new empty chat", async () => {
  const { opened } = await run({ answer: "Delete", id: "c1" });
  assert.equal(opened, null);
});

test("not confirmed, or the open chat still answering: nothing is deleted", async () => {
  assert.deepEqual((await run({ answer: undefined })).requests, []);
  const busy = await run({ answer: "Delete", busy: true, id: "c1" });
  assert.deepEqual(busy.requests, []);
  assert.equal(busy.asked.length, 0);
});

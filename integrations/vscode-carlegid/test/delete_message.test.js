"use strict";

// The bin under a stored message (the owner, 2026-11-16): the webview draws it under the questions and the answers
// of a stored chat and posts "deleteMessage"; the panel asks a modal confirmation, then DELETE
// /api/conversations/{id}/messages/{message} and draws the chat again. Nothing is deleted without the confirmation
// or while CarlEgid answers.

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const path = require("path");
const { createFakeVscode, withFakeVscode, fakeContext } = require("./fake_vscode");

const ROOT = path.join(__dirname, "..");

test("the webview draws the bin under stored questions and answers and posts deleteMessage", () => {
  const source = fs.readFileSync(path.join(ROOT, "media", "chat_turns.js"), "utf8");
  assert.match(source, /if \(extra\.messageId\) node\.append\(deleteButton\(extra\.messageId, "user"\)\)/);
  assert.match(source, /current\.root\.append\(deleteButton\(message\.id, "assistant"\)\)/);
  assert.match(source, /type: "deleteMessage", messageId, role/);
  assert.match(fs.readFileSync(path.join(ROOT, "media", "icons.js"), "utf8"), /\btrash: svg\(/);
});

function panelWith(busy) {
  const requests = [];
  const app = {
    conversationId: "c1", busy, context: fakeContext(), attachments: [],
    t: (text, params) => (params ? text.replace(/\{(\w+)\}/g, (_, k) => String(params[k])) : text),
    on: () => ({ dispose() {} }), emit() {}, options: () => ({}), setOptions: async (o) => o, setConversation: async () => {},
    workspaceFolder: () => "",
    client: { has: async () => true, request: async (url, options = {}) => { requests.push([options.method || "GET", url]); return { deleted: ["m1"] }; } },
  };
  return { app, requests };
}

async function run({ busy = false, answer }, role = "user") {
  const fake = createFakeVscode();
  const asked = [];
  fake.vscode.window.showWarningMessage = (...args) => { asked.push(args); return Promise.resolve(answer); };
  let result;
  await withFakeVscode(fake.vscode, async () => {
    const { ChatPanel } = require("../src/chat_panel");
    const { app, requests } = panelWith(busy);
    const panel = new ChatPanel(app, {});
    const posted = [];
    panel.panel = { webview: { postMessage: (m) => posted.push(m) }, visible: true };
    panel.ready = true;
    let reloaded = 0;
    panel.loadHistory = async () => { reloaded += 1; };
    await panel.onMessage({ type: "deleteMessage", messageId: "m1", role });
    result = { asked, requests, posted, reloaded };
  });
  return result;
}

test("confirmed: DELETE of that message, then the chat is drawn again", async () => {
  const { asked, requests, reloaded } = await run({ answer: "Delete" });
  assert.equal(asked.length, 1);
  assert.equal(asked[0][0], "Delete this message?");
  assert.equal(asked[0][1].modal, true);
  assert.match(asked[0][1].detail, /Only this message/);
  assert.deepEqual(requests, [["DELETE", "/api/conversations/c1/messages/m1"]]);
  assert.equal(reloaded, 1);
});

test("an answer says the whole turn goes; cancelled: nothing is deleted", async () => {
  const { asked, requests, reloaded } = await run({ answer: undefined }, "assistant");
  assert.match(asked[0][1].detail, /whole answer/);
  assert.deepEqual(requests, []);
  assert.equal(reloaded, 0);
});

test("while CarlEgid answers: a notice, no question and no request", async () => {
  const { asked, requests, posted } = await run({ busy: true, answer: "Delete" });
  assert.equal(asked.length, 0);
  assert.deepEqual(requests, []);
  assert.ok(posted.some((m) => m.type === "notice" && m.text === "Wait for CarlEgid to finish answering"));
});

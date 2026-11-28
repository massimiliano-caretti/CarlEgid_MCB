"use strict";

// The chat webview script is split into ordered parts sharing one global scope (lib/webview_scripts.js): loaded as
// separate scripts, one after another in the same page, they must work like one script (the other tests run their
// concatenation).

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const { WEBVIEW_SCRIPTS, CHAT_SCRIPTS } = require("../lib/webview_scripts");

const ROOT = path.join(__dirname, "..");

function fakeNode(extra = {}) {
  const listeners = {};
  return {
    listeners,
    addEventListener(type, handler) { (listeners[type] = listeners[type] || []).push(handler); },
    querySelector: () => null,
    querySelectorAll: () => [],
    closest: () => null,
    ...extra,
  };
}

test("every listed script exists and the chat parts end with media/chat.js", () => {
  for (const [folder, name] of WEBVIEW_SCRIPTS) assert.ok(fs.existsSync(path.join(ROOT, folder, name)), name);
  assert.equal(CHAT_SCRIPTS[0], "chat_base.js");
  assert.equal(CHAT_SCRIPTS[CHAT_SCRIPTS.length - 1], "chat.js");
});

test("the parts loaded as separate scripts share their state and helpers", () => {
  const posted = [];
  const clicks = [];
  const button = { disabled: false, click: () => clicks.push("allow_once") };
  const holder = { querySelectorAll: () => [button] };
  const promptBox = fakeNode({ querySelector: (selector) => (selector === ".card-holder.permission" ? holder : null) });
  const nodes = { header: fakeNode(), log: fakeNode(), activity: fakeNode(), prompt: promptBox, composer: fakeNode() };
  const document = fakeNode({ getElementById: (id) => nodes[id] || null });
  const window = fakeNode({ CarlEgidRender: {}, CarlEgidMentions: {}, CarlEgidToolRows: {}, CarlEgidIcons: {} });
  const context = vm.createContext({ window, document, acquireVsCodeApi: () => ({ postMessage: (m) => posted.push(m) }) });
  for (const name of CHAT_SCRIPTS) {
    vm.runInContext(fs.readFileSync(path.join(ROOT, "media", name), "utf8"), context, { filename: name });
  }
  assert.equal(JSON.stringify(posted), JSON.stringify([{ type: "ready" }]));   // the last part ran, once
  const event = { key: "1", target: fakeNode(), ctrlKey: false, metaKey: false, altKey: false, preventDefault() {} };
  for (const handler of document.listeners.keydown || []) handler(event);  // chat.js uses chat_base.js's state
  assert.deepEqual(clicks, ["allow_once"]);
});

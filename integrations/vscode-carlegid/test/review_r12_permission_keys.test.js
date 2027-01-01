"use strict";

/**
 * The 1-9 keys of the chat webview answer the permission prompt only when typed with the empty input box (or no
 * field) focused: a digit typed in another field (the "Search chats" box, the plan editor) never decides.
 * media/chat.js is run in a vm context with a minimal fake DOM (no jsdom here).
 */

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const SOURCE = require("../lib/webview_scripts").CHAT_SCRIPTS.map((name) => fs.readFileSync(path.join(__dirname, "..", "media", name), "utf8")).join("\n");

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

function loadChat() {
  const clicks = [];
  const button = { disabled: false, click: () => clicks.push("allow_once") };
  const holder = { querySelectorAll: () => [button] };
  const promptBox = fakeNode({ querySelector: (selector) => (selector === ".card-holder.permission" ? holder : null) });
  const input = fakeNode({ value: "" });
  input.closest = (selector) => (/textarea/.test(selector) ? input : null);
  const nodes = { header: fakeNode(), log: fakeNode(), activity: fakeNode(), prompt: promptBox, composer: fakeNode(), input };
  const document = fakeNode({ getElementById: (id) => nodes[id] || null });
  const window = fakeNode({ CarlEgidRender: {}, CarlEgidMentions: {}, CarlEgidToolRows: {}, CarlEgidIcons: {} });
  const context = { window, document, acquireVsCodeApi: () => ({ postMessage: () => {} }) };
  vm.runInNewContext(SOURCE, context);
  const keydown = (target) => {
    const event = { key: "1", target, ctrlKey: false, metaKey: false, altKey: false, preventDefault() {} };
    for (const handler of document.listeners.keydown || []) handler(event);
  };
  return { keydown, clicks, input };
}

test("a digit in the empty input box answers the permission prompt", () => {
  const chat = loadChat();
  chat.keydown(chat.input);
  assert.deepEqual(chat.clicks, ["allow_once"]);
  const other = loadChat();
  other.keydown(fakeNode());                                  // focus on the conversation, not in a field
  assert.deepEqual(other.clicks, ["allow_once"]);
});

test("a digit typed in the chat search or the plan editor never decides", () => {
  for (const tag of ["input", "textarea"]) {
    const chat = loadChat();
    const field = fakeNode({ value: "" });
    field.closest = (selector) => (selector.includes(tag) ? field : null);
    chat.keydown(field);
    assert.deepEqual(chat.clicks, [], `typed in a ${tag}`);
  }
});

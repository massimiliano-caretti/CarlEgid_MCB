"use strict";

/** The context menu of the background script: a request is always queued, even when the page cannot be read. */

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const tick = () => new Promise((resolve) => setTimeout(resolve, 5));

/** The background script with a fake browser API: settings unreadable, the session storage recorded. */
function loadBackground() {
  const listeners = {};
  const listen = (name) => ({ addListener: (fn) => { listeners[name] = fn; } });
  const session = [];
  const chrome = {
    contextMenus: { onClicked: listen("menu"), removeAll: async () => {}, create: () => {} },
    runtime: { onMessage: listen("message"), onInstalled: listen("installed"), onStartup: listen("startup"),
      getURL: (p) => p, openOptionsPage: () => {} },
    storage: {
      local: { get: () => Promise.reject(new Error("storage broken")) },
      session: { get: async () => ({}), set: async (value) => { session.push(value); }, remove: async () => {} },
      onChanged: listen("storage"),
    },
    i18n: { getMessage: (name) => name },
    sidePanel: { open: () => Promise.resolve(), setPanelBehavior: () => Promise.resolve() },
    windows: {},
  };
  const context = { chrome, console: { warn: () => {} }, URL, setTimeout };
  context.globalThis = context;
  const manifest = JSON.parse(fs.readFileSync(path.join(__dirname, "..", "manifest.json"), "utf8"));
  for (const file of manifest.background.scripts) {
    vm.runInNewContext(fs.readFileSync(path.join(__dirname, "..", file), "utf8"), context);
  }
  return { listeners, session };
}

test("'Summarize the page' still queues its request when the settings cannot be read", async () => {
  const { listeners, session } = loadBackground();
  listeners.menu({ menuItemId: "summarize_tab", pageUrl: "https://example.com/" }, { id: 3, windowId: 1, title: "Example" });
  await tick();
  assert.equal(session.length, 1);
  assert.equal(session[0].pendingRequest.action, "summarize_page");
  assert.equal(session[0].pendingRequest.page_url, "https://example.com/");
});

test("the popup's question is queued and answered when its page cannot be read", async () => {
  const { listeners } = loadBackground();
  const answers = [];
  const keepOpen = listeners.message({ type: "carlegid-ask-page", request: { action: "page_question" }, tab: { id: 1 } },
    {}, (reply) => answers.push(reply));
  assert.equal(keepOpen, true);
  await tick();
  assert.equal(answers.length, 1);
  assert.equal(answers[0].ok, true);
});

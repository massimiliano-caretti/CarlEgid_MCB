"use strict";

/**
 * The owner's status line script in the VS Code status bar (src/status.js): only a short first line is shown, a
 * "$(" of the script never becomes an icon, nothing when no script is configured; loaded at the end of a turn.
 */

const test = require("node:test");
const assert = require("node:assert/strict");
const { createFakeVscode, withFakeVscode } = require("./fake_vscode");

test("Status bar: the script line is short, literal, and only when configured", async () => {
  const fake = createFakeVscode();
  await withFakeVscode(fake.vscode, async () => {
    const { scriptLine } = require("../src/status");
    assert.equal(scriptLine({ configured: true, text: "main · 42%" }), "main · 42%");
    assert.equal(scriptLine({ configured: true, text: "x".repeat(41) }), "");
    assert.equal(scriptLine({ configured: false, text: "hidden" }), "");
    assert.equal(scriptLine(null), "");
    assert.equal(scriptLine({ configured: true, text: "$(alert) hi" }), "$​(alert) hi");
  });
});

test("Status bar: the script line is asked for the panel's chat and shown when idle", async () => {
  const fake = createFakeVscode();
  await withFakeVscode(fake.vscode, async () => {
    const { StatusBar } = require("../src/status");
    const listeners = {};
    const asked = [];
    const app = {
      t: (text) => text, on: (name, handler) => { listeners[name] = handler; return { dispose() {} }; },
      busy: false, activity: null, attachments: [], session: null, engineVersion: "", conversationId: "c1",
      options: () => ({}), client: { request: async (path, init) => { asked.push([path, init.body]); return { configured: true, text: "ok 1" }; } },
    };
    const bar = new StatusBar(app);
    listeners.turnEnd();
    await new Promise((resolve) => setTimeout(resolve, 10));
    assert.deepEqual(asked, [["/api/status-line", { conversation_id: "c1", model: null }]]);
    assert.match(bar.item.text, / · ok 1$/);
    bar.dispose();
  });
});

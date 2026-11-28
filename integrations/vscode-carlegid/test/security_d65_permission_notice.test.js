"use strict";

/**
 * A permission request while the panel is hidden: "Allow once" is offered only when the notification shows the whole
 * request. A long or multi-line one (a serial text, instrument commands) is approved in the panel, shown in full.
 */

const test = require("node:test");
const assert = require("node:assert/strict");
const { createFakeVscode, withFakeVscode } = require("./fake_vscode");

async function choicesFor(summary) {
  const fake = createFakeVscode();
  let choices = null;
  await withFakeVscode(fake.vscode, async () => {
    fake.vscode.window.showWarningMessage = (_text, ...offered) => { choices = offered; return Promise.resolve(undefined); };
    const { ChatPanel } = require("../src/chat_panel");
    const app = { t: (text) => text, language: "en", on: () => ({ dispose() {} }), pendingPermissions: new Map([["r1", {}]]) };
    const panel = new ChatPanel(app, {});
    await panel.notifyPermission({ request_id: "r1", tool: "elx_serial", summary });
  });
  return choices;
}

test("short request: allow once is offered", async () => {
  assert.deepEqual(await choicesFor("SEND to the board on /dev/ttyUSB0: ON"), ["Open the panel", "Allow once", "Deny"]);
});

test("long or multi-line request: only open the panel or deny", async () => {
  assert.deepEqual(await choicesFor(`SEND to the board on /dev/ttyUSB0: ${"x".repeat(400)}`), ["Open the panel", "Deny"]);
  assert.deepEqual(await choicesFor("Run this:\nrm something"), ["Open the panel", "Deny"]);
});

"use strict";

/**
 * The CarlEgid button works as Claude Code's (owner, 2026-11-06): the first press opens the workspace's chat, every
 * further press opens one more chat in a panel of its own; the button is there on the chat panels too.
 */

const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("path");
const { createFakeVscode, withFakeVscode, fakeContext } = require("./fake_vscode");

const manifest = require(path.join(__dirname, "..", "package.json"));

function fakePanels(vscode) {
  const created = [];
  vscode.window.createWebviewPanel = (viewType, title) => {
    const disposers = [];
    const panel = {
      viewType, title, visible: true, iconPath: null,
      webview: { html: "", cspSource: "vscode-resource:", asWebviewUri: (uri) => uri, postMessage: async () => true,
                 onDidReceiveMessage: () => ({ dispose() {} }) },
      reveal() {}, onDidDispose: (handler) => { disposers.push(handler); return { dispose() {} }; },
      onDidChangeViewState: () => ({ dispose() {} }),
      dispose() { disposers.forEach((handler) => handler()); },
    };
    created.push(panel);
    return panel;
  };
  return created;
}

test("the button opens the workspace's chat first, then a new chat at every press", async () => {
  const fake = createFakeVscode({ language: "en", settings: { shareContext: false } });
  const created = fakePanels(fake.vscode);
  const saved = globalThis.fetch;
  globalThis.fetch = async () => ({ ok: false, status: 404, statusText: "", json: async () => ({}), text: async () => "" });
  try {
    await withFakeVscode(fake.vscode, async () => {
      const extension = require("../extension");
      const context = fakeContext();
      extension.activate(context);
      const press = fake.commands.get("carlegid.newChatPanel");
      await press();
      await press();
      await press();
      const chats = created.filter((panel) => panel.viewType === "carlegid.chat");
      assert.equal(chats.length, 3);
      assert.deepEqual(chats.slice(1).map((panel) => panel.title), ["CarlEgid 2", "CarlEgid 3"]);
      chats.forEach((panel) => panel.dispose());              // their timers (memory clock, chat reports) stop
      for (const item of context.subscriptions) if (item && item.dispose) item.dispose();
      extension.deactivate();
    });
  } finally {
    globalThis.fetch = saved;
  }
});

test("the editor-title button is the new-chat command, shown on the chat panels too", () => {
  const entry = manifest.contributes.menus["editor/title"].find((item) => item.group === "navigation@100");
  assert.equal(entry.command, "carlegid.newChatPanel");
  assert.ok(!entry.when.includes("activeWebviewPanelId"));
  const command = manifest.contributes.commands.find((item) => item.command === "carlegid.newChatPanel");
  assert.ok(command.icon && command.icon.dark.endsWith("carlegid-button.svg"));
});

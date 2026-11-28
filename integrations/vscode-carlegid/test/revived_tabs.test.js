"use strict";

/**
 * A CarlEgid tab VS Code restores after a window reload is drawn again (owner, 2026-11-11: the chat came back as a
 * blank page): the workspace's chat adopts the first one, the next ones become chats of their own; a run page or a
 * player is closed instead of staying blank. VS Code activates the extension for them (onWebviewPanel).
 */

const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("path");
const { createFakeVscode, withFakeVscode, fakeContext } = require("./fake_vscode");

const manifest = require(path.join(__dirname, "..", "package.json"));

function restoredTab(viewType) {
  const disposers = [];
  return {
    viewType, title: "CarlEgid", visible: true, iconPath: null, disposed: false,
    webview: { html: "", options: {}, cspSource: "vscode-resource:", asWebviewUri: (uri) => uri, postMessage: async () => true,
               onDidReceiveMessage: () => ({ dispose() {} }) },
    reveal() {}, onDidDispose: (handler) => { disposers.push(handler); return { dispose() {} }; },
    onDidChangeViewState: () => ({ dispose() {} }),
    dispose() { this.disposed = true; disposers.forEach((handler) => handler()); },
  };
}

test("restored chat tabs are drawn again, the other CarlEgid tabs are closed", async () => {
  const fake = createFakeVscode({ language: "en", settings: { shareContext: false } });
  const serializers = new Map();
  fake.vscode.window.registerWebviewPanelSerializer = (viewType, serializer) => {
    serializers.set(viewType, serializer);
    return { dispose() {} };
  };
  const saved = globalThis.fetch;
  globalThis.fetch = async () => ({ ok: false, status: 404, statusText: "", json: async () => ({}), text: async () => "" });
  try {
    await withFakeVscode(fake.vscode, async () => {
      const extension = require("../extension");
      const context = fakeContext();
      extension.activate(context);
      const first = restoredTab("carlegid.chat");
      const second = restoredTab("carlegid.chat");
      await serializers.get("carlegid.chat").deserializeWebviewPanel(first, undefined);
      await serializers.get("carlegid.chat").deserializeWebviewPanel(second, undefined);
      for (const tab of [first, second]) {
        assert.match(tab.webview.html, /<main id="log"/);
        assert.equal(tab.webview.options.enableScripts, true);
      }
      assert.equal(second.title, "CarlEgid 2");
      const run = restoredTab("carlegid.run");
      await serializers.get("carlegid.run").deserializeWebviewPanel(run, undefined);
      assert.equal(run.disposed, true);
      [first, second].forEach((tab) => tab.dispose());        // their timers (memory clock, chat reports) stop
      for (const item of context.subscriptions) if (item && item.dispose) item.dispose();
      extension.deactivate();
    });
  } finally {
    globalThis.fetch = saved;
  }
});

test("VS Code activates the extension for the tabs it restores", () => {
  for (const viewType of ["carlegid.chat", "carlegid.run", "carlegid.audio"]) {
    assert.ok(manifest.activationEvents.includes(`onWebviewPanel:${viewType}`), viewType);
  }
});

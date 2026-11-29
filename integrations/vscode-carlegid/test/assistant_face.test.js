"use strict";

/**
 * CarlEgid's face sits left of every answer in the editor chat, as in the browser chat (owner, 2026-11-21): the
 * image ships with the extension, reaches the webview through asWebviewUri and the panel's CSP lets it load.
 */

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const path = require("path");
const { loadWebview } = require("./support_webview");
const { createFakeVscode, withFakeVscode, fakeContext } = require("./fake_vscode");

const ROOT = path.join(__dirname, "..");
const FACE = "vscode-webview://panel/media/carlegid.svg";

function avatarOf(turn) {
  const [first, second] = turn.children;
  assert.equal(first.tagName, "IMG");
  assert.ok(first.classList.contains("assistant-avatar"));
  assert.equal(first.src, FACE);
  assert.equal(first.alt, "");
  assert.ok(second.classList.contains("assistant-body"), "the answer's column follows the face");
  assert.ok(second.querySelector(".turn-body") && second.querySelector(".turn-footer"));
  return first;
}

test("a live answer and a stored answer both open with CarlEgid's face, controls kept", () => {
  const chat = loadWebview({ face: FACE });
  chat.post({ type: "history", conversationId: "c1", messages: [
    { id: "u1", role: "user", content: "hello" },
    { id: "a1", role: "assistant", content: "Good morning." },
  ] });
  const stored = chat.log.querySelectorAll(".message.assistant");
  assert.equal(stored.length, 1);
  avatarOf(stored[0]);
  assert.ok(stored[0].querySelector(".copy") && stored[0].querySelector(".delete"), "copy and delete stay");

  chat.post({ type: "event", event: { type: "token", text: "Streaming" } });
  const turns = chat.log.querySelectorAll(".message.assistant");
  assert.equal(turns.length, 2);
  avatarOf(turns[1]);
  assert.ok(turns[1].querySelector(".copy"));
});

test("the CE mark ships inside the extension, identical to the browser's (no inherited face)", () => {
  const shipped = fs.readFileSync(path.join(ROOT, "media", "carlegid.svg"));
  const browser = fs.readFileSync(path.join(ROOT, "..", "..", "interface", "assets", "carlegid.svg"));
  assert.ok(shipped.equals(browser));
});

test("the chat page carries the face's webview URI and its CSP lets the image load", async () => {
  const fake = createFakeVscode({ language: "en", settings: { shareContext: false } });
  const pages = [];
  fake.vscode.Uri = { ...(fake.vscode.Uri || {}), joinPath: (base, ...parts) => ({ fsPath: path.join(base.fsPath, ...parts) }) };
  fake.vscode.window.createWebviewPanel = (viewType) => {
    const webview = { html: "", cspSource: "vscode-resource:", postMessage: async () => true,
      asWebviewUri: (uri) => `vscode-resource:${uri.fsPath}`, onDidReceiveMessage: () => ({ dispose() {} }) };
    const disposers = [];
    const panel = { viewType, webview, visible: true, reveal() {}, onDidChangeViewState: () => ({ dispose() {} }),
      onDidDispose: (handler) => { disposers.push(handler); return { dispose() {} }; },
      dispose() { disposers.forEach((handler) => handler()); } };
    pages.push(panel);
    return panel;
  };
  const saved = globalThis.fetch;
  globalThis.fetch = async () => ({ ok: false, status: 404, statusText: "", json: async () => ({}), text: async () => "" });
  try {
    await withFakeVscode(fake.vscode, async () => {
      const extension = require("../extension");
      const context = fakeContext();
      extension.activate(context);
      await fake.commands.get("carlegid.newChatPanel")();
      const chat = pages.find((panel) => panel.viewType === "carlegid.chat");
      const html = chat.webview.html;
      const face = `vscode-resource:${path.join(ROOT, "media", "carlegid.svg")}`;
      assert.ok(html.includes(`<body data-face="${face}">`));
      const csp = html.match(/Content-Security-Policy" content="([^"]+)"/)[1];
      const imgSrc = csp.split(";").map((part) => part.trim()).find((part) => part.startsWith("img-src "));
      assert.ok(imgSrc.split(/\s+/).includes("vscode-resource:"), imgSrc);
      pages.forEach((panel) => panel.dispose());
      for (const item of context.subscriptions) if (item && item.dispose) item.dispose();
      extension.deactivate();
    });
  } finally {
    globalThis.fetch = saved;
  }
});

test("CarlEgid's round face sits just before Send, as the browser's voice button, and opens his window", () => {
  const chat = loadWebview({ face: FACE });
  const button = chat.byId("voiceFace");
  assert.ok(button, "the face button is in the composer");
  const order = button.parentNode.children.map((node) => node.id || node.tagName);
  assert.equal(order.indexOf("voiceFace") + 1, order.indexOf("send"), "right before Send");
  assert.equal(button.querySelector("img").src, FACE);
  button.click();
  assert.equal(JSON.stringify(chat.posted.filter((m) => m.type === "command")), '[{"type":"command","name":"companion"}]');
});

test("no face given: no round button, the composer as before", () => {
  const chat = loadWebview();
  assert.equal(chat.byId("voiceFace"), null);
});

test("an empty chat opens with the CE mark as a turning coin and its MCB badge, as the browser's", () => {
  const chat = loadWebview({ face: FACE });
  chat.post({ type: "history", conversationId: "c1", messages: [] });
  const coin = chat.log.querySelector("welcome-coin");
  assert.ok(coin, "the coin is on the empty chat");
  const faces = coin.querySelectorAll("img");
  assert.equal(faces.length, 8);                                       // face, six layers, back
  assert.ok(faces.every((img) => img.src === FACE));
  assert.equal(chat.log.querySelector("welcome-badge").textContent, "MCB");
});

"use strict";

/**
 * The model button's menu says something useful under each model (the owner, 2026-11-28), as the browser's selector:
 * its abilities, size and context (init.modelInfo, src/chat_panel.js). The effort has its own pill beside the model,
 * always in sight (Auto, Low, Medium, High, Max as Claude's), its menu saying what each level does.
 */

const test = require("node:test");
const assert = require("node:assert/strict");
const { loadWebview } = require("./support_webview");

function chatWithModels() {
  const chat = loadWebview();
  chat.post({ type: "init", strings: {}, options: { model: "auto" }, efforts: ["auto", "fast", "normal", "deep", "heavy"],
    verificationLevels: [], models: ["auto", "qwen:9b", "bare:1b"], busy: false, features: [],
    modelInfo: { "qwen:9b": { tools: true, vision: true, thinking: true, tuned: false, remote: false, params: "9.0B",
      bytes: 6548748919, context: 262144 } } });
  return chat;
}

test("the model menu shows each model's abilities, size and context (no efforts: they have their own pill)", () => {
  const chat = chatWithModels();
  chat.byId("modelButton").click();
  const details = chat.byId("input").parentNode.parentNode.parentNode.querySelectorAll("popup-detail")
    .map((node) => node.textContent);
  assert.deepEqual(details, [
    "CarlEgid picks the model for each request",
    "agent · vision · reasoning · 9.0B · 6.5 GB · context 256k",
    "Model",                                                    // no facts known: as before
  ]);
});

test("the effort pill beside the model shows the level, and its menu chooses it with what each does", () => {
  const chat = chatWithModels();
  const pill = chat.byId("effortButton");
  assert.ok(pill, "the effort pill is in the box");
  const row = pill.parentNode.children.map((node) => node.id).filter(Boolean);
  assert.equal(row.indexOf("effortButton"), row.indexOf("modelButton") + 1, "right after the model");
  assert.equal(pill.querySelector("effort-name").textContent, "Auto");
  pill.click();
  const items = chat.document.body.querySelectorAll("menu-item");
  assert.deepEqual(items.map((item) => item.querySelector("menu-label").textContent), ["Auto", "Low", "Medium", "High", "Max"]);
  assert.equal(items[3].querySelector("menu-detail").textContent, "more steps for harder tasks");
  assert.equal(items[3].title, "Effort: more steps for harder tasks");
  items[3].click();
  assert.equal(chat.byId("effortButton").querySelector("effort-name").textContent, "High");
  assert.equal(chat.posted.filter((m) => m.type === "options").at(-1).options.effort, "deep");
});

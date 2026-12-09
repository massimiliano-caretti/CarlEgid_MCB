"use strict";

/**
 * The engine of the chat's model (engine selector, src/engine_choice.js), as the browser's model menu offers it: a
 * quick pick with Automatic and the engines that serve the same weights (GET / PUT /api/models/{model}/engine); the
 * model menu and "/engine" offer it only when /api/config says engine_selector. A colibrì / vLLM model of this
 * computer (stays_local) is never "leaves this computer".
 */

const test = require("node:test");
const assert = require("node:assert/strict");
const { createFakeVscode, withFakeVscode } = require("./fake_vscode");
const { loadWebview } = require("./support_webview");

const t = (text, params) => String(text).replace(/\{(\w+)\}/g, (_, k) => String(params?.[k]));
const OPTIONS = [
  { engine: "ollama", label: "Ollama", available: true, reason: "", running: null },
  { engine: "llamacpp", label: "llama.cpp", available: true, reason: "", running: null },
  { engine: "colibri", label: "colibrì", available: true, reason: "", running: false },
  { engine: "vllm", label: "vLLM", available: false, reason: "vLLM serves Hugging Face folders", running: null },
];
const STATE = { model: "qwen3.5:9b", selector: true, preference: "auto", today: "llamacpp", options: OPTIONS };
const fake = createFakeVscode();
const E = withFakeVscode(fake.vscode, () => require("../src/engine_choice"));   // it keeps this fake vscode

function fakeApp(answer) {
  const requests = [];
  return {
    requests, t,
    options: () => ({ model: "qwen3.5:9b" }),
    client: {
      request: async (url, options = {}) => {
        requests.push([options.method || "GET", url, options.body]);
        return typeof answer === "function" ? answer(url, options) : answer;
      },
    },
  };
}

test("engineItems: Automatic with today's engine, the engines of the same weights, the chosen one marked", () => {
  const { engineItems } = E;
  const items = engineItems({ ...STATE, preference: "llamacpp" }, t);
  assert.deepEqual(items.map((item) => [item.engine, item.label, item.description || ""]), [
    ["auto", "  Automatic (llama.cpp)", ""],
    ["ollama", "  Ollama", ""],
    ["llamacpp", "● llama.cpp", ""],
    ["colibri", "  colibrì", "started when needed"],                 // vLLM: never the same weights
  ]);
  const one = { ...STATE, options: OPTIONS.map((o) => ({ ...o, available: o.engine === "ollama" })) };
  assert.deepEqual(engineItems(one, t), []);                          // one engine only: nothing to choose
  assert.deepEqual(engineItems({ ...STATE, selector: false }, t), []);
  const kept = engineItems({ ...one, preference: "colibri" }, t);     // the chosen engine stays, to go back to Automatic
  assert.deepEqual(kept.map((item) => [item.engine, item.available]), [["auto", undefined], ["ollama", true], ["colibri", false]]);
});

test("chooseEngine: the quick pick saves the choice with PUT, Escape changes nothing", async () => {
  const picks = [];
  {
    const { chooseEngine } = E;
    fake.vscode.window.showQuickPick = async (items, options) => {
      picks.push({ items, options });
      return picks.length === 1 ? items.find((item) => item.engine === "ollama") : undefined;
    };
    const app = fakeApp((url, options) => (options.method === "PUT" ? { ...STATE, preference: options.body.engine } : STATE));
    const saved = await chooseEngine(app, "qwen3.5:9b");
    assert.equal(saved.preference, "ollama");
    assert.deepEqual(app.requests, [["GET", "/api/models/qwen3.5%3A9b/engine", undefined],
      ["PUT", "/api/models/qwen3.5%3A9b/engine", { engine: "ollama" }]]);
    assert.equal(picks[0].options.title, "Engine of qwen3.5:9b");
    assert.ok(fake.messages.some(([kind, text]) => kind === "info" && text === "Engine of qwen3.5:9b: Ollama"));
    const again = fakeApp(STATE);
    assert.equal(await chooseEngine(again, "qwen3.5:9b"), undefined);         // dismissed: no PUT
    assert.deepEqual(again.requests.map((r) => r[0]), ["GET"]);
    const auto = fakeApp(STATE);
    await chooseEngine(auto, "auto");                                          // Automatic model: nothing asked
    assert.deepEqual(auto.requests, []);
  }
});

test("an engine reading another file (a Strata pack) is marked, and the pick says answers differ", async () => {
  const { engineItems, chooseEngine } = E;
  const strata = { engine: "strata", label: "Strata", available: true, reason: "", running: false,
    other_file: "Strata reads another file of qwen3.5:9b: Inkling-2-Mini-SQ-10.strata" };
  const packed = { ...STATE, options: [...OPTIONS, strata] };
  const item = engineItems(packed, t).find((entry) => entry.engine === "strata");
  assert.deepEqual([item.description, item.detail, item.otherFile],
    ["another file of the model", strata.other_file, true]);
  assert.ok(engineItems(STATE, t).every((entry) => !entry.otherFile));
  const holders = [];
  fake.vscode.window.showQuickPick = async (items, options) => { holders.push(options.placeHolder); return undefined; };
  await chooseEngine(fakeApp(packed), "qwen3.5:9b");
  await chooseEngine(fakeApp(STATE), "qwen3.5:9b");
  assert.match(holders[0], /another file of the model gives different answers/);
  assert.match(holders[1], /the same weights, so the same answers/);
});

test("engineSelectorOn reads /api/config, an error means off", async () => {
  const { engineSelectorOn } = E;
  assert.equal(await engineSelectorOn(fakeApp({ engine_selector: true }).client), true);
  assert.equal(await engineSelectorOn(fakeApp({}).client), false);
  assert.equal(await engineSelectorOn({ request: async () => { throw new Error("down"); } }), false);
});

function chatWith(engineSelector, model = "qwen:9b") {
  const chat = loadWebview();
  chat.post({ type: "init", strings: {}, options: { model }, efforts: ["auto"], verificationLevels: [],
    models: ["auto", "qwen:9b"], busy: false, features: [], modelInfo: {} });
  if (engineSelector) chat.post({ type: "engineSelector", on: true });
  return chat;
}

const popupLabels = (chat) => chat.byId("input").parentNode.parentNode.parentNode.querySelectorAll("popup-label")
  .map((node) => node.textContent);

test("the model menu offers the engine only with the selector on and a chosen model", () => {
  const off = chatWith(false);
  off.byId("modelButton").click();
  assert.ok(!popupLabels(off).some((label) => label.includes("Engine")));
  const on = chatWith(true);
  on.byId("modelButton").click();
  assert.equal(popupLabels(on).at(-1).trim(), "Engine…");
  const auto = chatWith(true, "auto");
  auto.byId("modelButton").click();
  assert.ok(!popupLabels(auto).some((label) => label.includes("Engine")));
});

test("a colibrì / vLLM model of this computer is not marked as leaving it", async () => {
  await withFakeVscode(createFakeVscode().vscode, async () => {
    const { ChatPanel } = require("../src/chat_panel");
    const panel = Object.create(ChatPanel.prototype);
    panel.app = { client: { request: async () => [
      { name: "claude-x@anthropic", source: "remote" }, { name: "qwen@colibri", source: "remote", stays_local: true }] } };
    await panel.models();
    assert.equal(panel.modelInfo["claude-x@anthropic"].remote, true);
    assert.equal(panel.modelInfo["qwen@colibri"].remote, false);
  });
});

"use strict";

/**
 * Memory clock of the chat panel's input box: lib/render.js gives the texts (the same as the web interface's
 * memory_clock.js); the extension host asks the engine (GET /api/conversations/{id}/warm-state, read-only) when the
 * panel opens, when the chat changes, after a turn and every minute, and posts it to the webview; the webview
 * counts down between two refreshes and fills the context ring of a chat just opened.
 */

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const R = require("../lib/render");
const { createFakeVscode, withFakeVscode, fakeContext } = require("./fake_vscode");

const SOURCE = require("../lib/webview_scripts").CHAT_SCRIPTS.map((name) => fs.readFileSync(path.join(__dirname, "..", "media", name), "utf8")).join("\n");
const tick = () => new Promise((resolve) => setTimeout(resolve, 10));
const click = (node) => (node.listeners.click || []).forEach((h) => h({ preventDefault() {}, currentTarget: node }));

const WARM = { enabled: true, busy: false, model: "main:7b", loaded: true, seconds_left: 125, kept: false, warm: true,
  reason: "", reload_tokens: 9800, context: { used: 9800, window: 16384 } };
const COLD = { ...WARM, seconds_left: 1440, warm: false, reason: "other", reload_tokens: 12345, context: null };

test("render: countdown label, warm / cold lines, unloaded, kept, busy, unknown, translated", () => {
  assert.equal(R.formatLeft(59.9), "59 s");
  assert.equal(R.formatLeft(1440), "24 min");
  const warm = R.memoryClockParts(WARM, 125);
  assert.deepEqual([warm.label, warm.level, warm.warm], ["2m", "loaded", true]);      // short, as the browser's
  assert.deepEqual([R.shortLeft(59.9), R.shortLeft(1440), R.shortLeft(-3)], ["59s", "24m", "0s"]);
  assert.deepEqual(warm.lines, ["main:7b", "Model in memory: 2 min", "Chat warm: fast reply"]);
  const cold = R.memoryClockParts(COLD, 1440);
  assert.equal(cold.lines[2], "Chat cold: the conversation will be re-read (~12,345 tokens)");
  const gone = R.memoryClockParts(WARM, 0);
  assert.deepEqual([gone.label, gone.level, gone.warm], ["unloaded", "unloaded", false]);
  assert.equal(gone.lines[1], "Model unloaded — the next message reloads it");
  assert.equal(R.memoryClockParts({ ...WARM, loaded: false }, null).level, "unloaded");
  assert.equal(R.memoryClockParts({ ...WARM, kept: true, seconds_left: null }, null).label, "loaded");
  assert.equal(R.memoryClockParts({ ...WARM, busy: true }, 125).label, "in use");
  assert.equal(R.memoryClockParts({ ...WARM, loaded: null }, null).level, "unknown");
  assert.equal(R.memoryClockParts({ ...COLD, reload_tokens: 0 }, 10).lines[2], "Chat cold: the next message re-reads the conversation");
  const it = (text, params) => R.fill({ "{minutes} min": "{minutes} minuti", "Chat warm: fast reply": "Chat calda" }[text] || text, params);
  const translated = R.memoryClockParts(WARM, 125, it);
  assert.deepEqual([translated.label, translated.lines[1], translated.lines[2]], ["2m", "Model in memory: 2 minuti", "Chat calda"]);
});

// --------------------------------------------------------------------------- //
// Webview: a small fake DOM (elements found by id anywhere under the fixed nodes)
// --------------------------------------------------------------------------- //

class Node {
  constructor(tag) {
    this.tagName = String(tag).toUpperCase(); this.children = []; this.parentNode = null; this.attrs = {};
    this.listeners = {}; this.classes = new Set(); this.hidden = false; this._text = ""; this.style = {}; this.dataset = {};
    this.id = ""; this.title = ""; this.value = "";
  }
  get className() { return [...this.classes].join(" "); }
  set className(value) { this.classes = new Set(String(value).split(/\s+/).filter(Boolean)); }
  get classList() {
    const set = this.classes;
    return { add: (...c) => c.forEach((x) => set.add(x)), remove: (...c) => c.forEach((x) => set.delete(x)),
      contains: (c) => set.has(c), toggle: (c, on) => { const v = on === undefined ? !set.has(c) : Boolean(on); if (v) set.add(c); else set.delete(c); return v; } };
  }
  set textContent(value) { this.children = []; this._text = String(value); }
  get textContent() { return this._text + this.children.map((c) => c.textContent).join(""); }
  set innerHTML(value) {
    this.children = []; this._text = "";
    // the context ring's SVG: its circles are looked up by class
    for (const name of String(value).match(/class="([\w-]+)"/g) || []) {
      const circle = new Node("circle");
      circle.className = name.slice(7, -1);
      this.append(circle);
    }
  }
  insertAdjacentHTML() {}
  append(...nodes) { for (const n of nodes) { if (!(n instanceof Node)) { const t = new Node("#text"); t._text = String(n); this.children.push(t); continue; } n.parentNode = this; this.children.push(n); } }
  prepend(...nodes) { this.append(...nodes); }
  appendChild(node) { this.append(node); return node; }
  replaceChildren(...nodes) { this.children = []; this._text = ""; this.append(...nodes); }
  remove() { if (this.parentNode) this.parentNode.children = this.parentNode.children.filter((c) => c !== this); }
  setAttribute(name, value) { this.attrs[name] = String(value); }
  getAttribute(name) { return name in this.attrs ? this.attrs[name] : null; }
  removeAttribute(name) { delete this.attrs[name]; }
  addEventListener(type, handler) { (this.listeners[type] = this.listeners[type] || []).push(handler); }
  focus() {}
  closest() { return null; }
  matches(selector) { return selector.split(",").some((s) => s.trim().split(".").filter(Boolean).every((c) => this.classes.has(c))); }
  querySelectorAll(selector) {
    const found = [];
    const walk = (node) => node.children.forEach((child) => { if (child.matches(selector)) found.push(child); walk(child); });
    walk(this);
    return found;
  }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
}

function loadChat() {
  let clock = 5000000;
  const intervals = new Map();
  let nextId = 1;
  class FakeDate extends Date { static now() { return clock; } }
  const nodes = {};
  const sent = [];
  for (const id of ["header", "log", "activity", "prompt", "composer", "agents"]) nodes[id] = new Node("div");
  const byId = (id) => {
    if (nodes[id]) return nodes[id];
    let found = null;
    const walk = (node) => node.children.forEach((child) => { if (!found && child.id === id) found = child; if (!found) walk(child); });
    Object.values(nodes).forEach(walk);
    return found;
  };
  const windowListeners = {};
  const document = new Node("document");
  document.getElementById = byId;
  document.createElement = (tag) => new Node(tag);
  document.createElementNS = (ns, tag) => new Node(tag);
  document.addEventListener = () => {};
  const icons = new Proxy({}, { get: () => "<svg></svg>" });
  const window = {
    CarlEgidRender: R, CarlEgidMentions: { parseMentions: () => [] }, CarlEgidToolRows: {}, CarlEgidCodeRender: {},
    CarlEgidIcons: icons, addEventListener: (type, handler) => { (windowListeners[type] = windowListeners[type] || []).push(handler); },
  };
  const context = {
    window, document, Date: FakeDate, navigator: {},
    acquireVsCodeApi: () => ({ postMessage: (m) => sent.push(m), getState: () => null, setState() {} }),
    setInterval: (fn) => { const id = nextId++; intervals.set(id, fn); return id; },
    clearInterval: (id) => intervals.delete(id), setTimeout: () => 0, clearTimeout: () => {},
    requestAnimationFrame: () => 0, cancelAnimationFrame: () => {}, console,
    getComputedStyle: () => ({ getPropertyValue: () => "" }),   // autoGrow of the input box
  };
  vm.runInNewContext(SOURCE, context);
  const post = (data) => (windowListeners.message || []).forEach((h) => h({ data }));
  post({ type: "init", strings: {}, options: { model: "auto" }, efforts: [], verificationLevels: [], models: ["auto"], busy: false, features: [] });
  const chip = () => byId("memoryClock");
  return {
    post, chip, gauge: () => byId("gauge"), byId, sent, composer: nodes.composer,
    advance: (ms) => { clock += ms; for (const fn of [...intervals.values()]) fn(); },
    ticking: () => intervals.size > 0,
  };
}

test("webview: always shown (0m for a new chat), countdown ticks to unloaded, in use while busy, ring of the chat just opened", () => {
  const chat = loadChat();
  assert.equal(chat.chip().hidden, false);                        // in the row from the start, as the browser's
  assert.equal(chat.chip().querySelector("memory-text").textContent, "0m");
  assert.equal(chat.gauge().hidden, false);                       // the ring too: 0% until measured
  assert.equal(chat.gauge().querySelector("context-pct").textContent, "0%");
  chat.post({ type: "memoryClock", state: WARM, opened: true });
  assert.equal(chat.chip().hidden, false);
  assert.equal(chat.chip().querySelector("memory-text").textContent, "2m");
  assert.ok(chat.chip().classes.has("warm") && chat.chip().classes.has("loaded"));
  assert.match(chat.chip().title, /Model in memory: 2 min\nChat warm: fast reply/);
  assert.equal(chat.gauge().hidden, false);                       // the ring shows the chat's last fill
  assert.match(chat.gauge().title, /60%/);
  assert.equal(chat.gauge().querySelector("context-pct").textContent, "60%");      // only the percentage inside
  chat.advance(66000);
  assert.equal(chat.chip().querySelector("memory-text").textContent, "59s");
  chat.advance(60000);
  assert.equal(chat.chip().querySelector("memory-text").textContent, "unloaded");
  assert.ok(chat.chip().classes.has("cold") && !chat.chip().hidden);   // shown when unloaded too
  chat.post({ type: "memoryClock", state: COLD, opened: true });
  assert.equal(chat.chip().querySelector("memory-text").textContent, "24m");
  assert.equal(chat.gauge().hidden, false);                       // no fill known for this chat: an empty ring
  assert.equal(chat.gauge().querySelector("context-pct").textContent, "0%");
  chat.post({ type: "busy", busy: true });
  assert.equal(chat.chip().querySelector("memory-text").textContent, "in use");
  chat.post({ type: "memoryClock", state: { enabled: false }, opened: false });
  assert.equal(chat.chip().hidden, true);                         // only the clock switched off hides it
  chat.post({ type: "memoryClock", state: null, opened: true });
  assert.deepEqual([chat.chip().hidden, chat.chip().querySelector("memory-text").textContent], [false, "0m"]);
});

test("webview: a click on the context ring compacts the chat, never during an answer", () => {
  const chat = loadChat();
  click(chat.gauge());
  assert.deepEqual({ ...chat.sent.at(-1) }, { type: "command", name: "compact" });
  chat.post({ type: "busy", busy: true });
  const before = chat.sent.length;
  click(chat.gauge());
  assert.equal(chat.sent.length, before);
});

// --------------------------------------------------------------------------- //
// Extension host: asks the engine (read-only route) and posts the state
// --------------------------------------------------------------------------- //

test("extension: the panel asks the warm-state of the workspace chat and posts it", async () => {
  const fake = createFakeVscode({ settings: { shareContext: false } });
  await withFakeVscode(fake.vscode, async () => {
    const { CarlEgidApp } = require("../src/app");
    const { ChatPanel } = require("../src/chat_panel");
    const context = fakeContext();
    const app = new CarlEgidApp(context);
    const asked = [];
    app.client.fetchImpl = async (url, options = {}) => {
      const { pathname } = new URL(url);
      asked.push(`${options.method || "GET"} ${pathname}`);
      const reply = pathname.endsWith("/warm-state") ? WARM : { id: "c1", messages: [] };
      const text = JSON.stringify(reply);
      return { ok: true, status: 200, statusText: "", json: async () => JSON.parse(text), text: async () => text };
    };
    const panel = new ChatPanel(app, {});
    const posted = [];
    panel.panel = { webview: { postMessage: (m) => posted.push(m) }, visible: true };
    panel.ready = true;
    await panel.refreshMemory(true);
    assert.deepEqual(posted.filter((m) => m.type === "memoryClock"), [{ type: "memoryClock", state: null, opened: true }]);
    await context.workspaceState.update("carlegid.conversationId", "c1");
    await panel.refreshMemory(true);
    const last = posted.filter((m) => m.type === "memoryClock").pop();
    assert.deepEqual(last, { type: "memoryClock", state: WARM, opened: true });
    assert.ok(asked.includes("GET /api/conversations/c1/warm-state"));
    assert.ok(asked.every((line) => line.startsWith("GET")));       // read-only: nothing is sent to a model
    panel.subscriptions.forEach((s) => s.dispose && s.dispose());
  });
});

// --------------------------------------------------------------------------- //
// The Model pill where the ON / OFF switch was (the owner, 2026-11-16), and Garr beside the self's button
// --------------------------------------------------------------------------- //

const ON = { running: true, loaded: ["main:7b"], on: true };
const OFF = { running: true, loaded: [], on: false };

test("render: the Model pill's texts (the same as the web interface's model_pill.js)", () => {
  assert.deepEqual(R.modelPillParts(ON), { on: true, lines: ["Model active: main:7b", "Click to unload it and free the memory"] });
  assert.deepEqual(R.modelPillParts(OFF, { model: "chat:9b" }).lines, ["Model off: no model loaded", "Click to load chat:9b"]);
  assert.equal(R.modelPillParts(OFF).lines[1], "Click to load the model");
  assert.deepEqual(R.modelPillParts(OFF, { inUse: true }), { on: true, lines: ["Model in use: ?", "Click to unload it and free the memory"] });
  assert.equal(R.modelPillParts(ON, { changing: true }).lines[1], "Loading or unloading the model…");
  assert.equal(R.modelPillParts(null).on, false);
});

test("webview: Model pill grey / green, no ON / OFF text, click unloads / loads, in use, hidden for a network user", () => {
  const chat = loadChat();
  const pill = chat.byId("modelPill");
  assert.ok(pill && pill.hidden);
  assert.equal(chat.byId("ollamaSwitch"), null);
  assert.ok(chat.sent.some((m) => m.type === "ollamaPower" && m.on === undefined));      // its state asked at start
  chat.post({ type: "ollamaPowerState", state: ON });
  assert.equal(pill.hidden, false);
  assert.equal(pill.textContent, "");                            // only the classic power icon, no text
  assert.ok(pill.classes.has("on") && !pill.classes.has("off") && !pill.querySelector("model-pill-led"));   // no led
  assert.equal(pill.title, "Model active: main:7b\nClick to unload it and free the memory");
  assert.equal(chat.composer.classes.has("model-unloaded"), false);
  assert.ok(chat.byId("modelButton").classes.has("model-up"));             // the model's name green while it is up
  click(pill);
  assert.deepEqual({ ...chat.sent.at(-1) }, { type: "ollamaPower", on: false, model: "" });
  assert.ok(pill.classes.has("busy"));
  const before = chat.sent.length;
  click(pill);                                                    // ignored while busy
  assert.equal(chat.sent.length, before);
  chat.post({ type: "ollamaPowerState", state: OFF, text: "Models unloaded and memory freed" });
  assert.ok(pill.classes.has("off") && !pill.classes.has("on") && !pill.classes.has("busy"));
  assert.equal(pill.title, "Model off: no model loaded\nClick to load the model");
  assert.equal(chat.composer.classes.has("model-unloaded"), true);          // every icon grey (chat.css)
  assert.equal(chat.byId("modelButton").classes.has("model-up"), false);
  click(pill);
  assert.deepEqual({ ...chat.sent.at(-1) }, { type: "ollamaPower", on: true, model: "" });
  chat.post({ type: "ollamaPowerState", state: ON });
  chat.post({ type: "busy", busy: true });
  assert.ok(pill.classes.has("in-use") && pill.title.startsWith("Model in use: main:7b"));
  chat.post({ type: "busy", busy: false });
  // the memory clock sees the model unloaded: the pill's state is asked again (once)
  const asked = chat.sent.length;
  chat.post({ type: "memoryClock", state: { ...WARM, loaded: false }, opened: false });
  chat.post({ type: "memoryClock", state: { ...WARM, loaded: false }, opened: false });
  assert.equal(chat.sent.slice(asked).filter((m) => m.type === "ollamaPower" && m.on === undefined).length, 1);
  chat.post({ type: "ollamaPowerState", state: null, text: "owner only", level: "warning" });
  assert.equal(pill.hidden, true);
  assert.equal(chat.composer.classes.has("model-unloaded"), false);
});

test("webview: no persons in CarlEgid: no P nor GARR button, the R button right after the Model pill", () => {
  const chat = loadChat();
  assert.equal(chat.byId("personalitySwitch"), null);
  assert.equal(chat.byId("garrSwitch"), null);
  const row = chat.byId("modelPill").parentNode.children;
  assert.equal(row.indexOf(chat.byId("remoteSwitch")), row.indexOf(chat.byId("modelPill")) + 1);
  chat.post({ type: "ollamaPowerState", state: OFF });
  assert.equal(chat.composer.classes.has("model-unloaded"), true);
});

test("extension: a load / unload from the pill reads the memory clock again", async () => {
  const fake = createFakeVscode({ settings: { shareContext: false } });
  await withFakeVscode(fake.vscode, async () => {
    const { CarlEgidApp } = require("../src/app");
    const { ChatPanel } = require("../src/chat_panel");
    const context = fakeContext();
    const app = new CarlEgidApp(context);
    await context.workspaceState.update("carlegid.conversationId", "c1");
    const asked = [];
    app.client.fetchImpl = async (url, options = {}) => {
      const { pathname } = new URL(url);
      asked.push(`${options.method || "GET"} ${pathname}`);
      const reply = pathname.endsWith("/warm-state") ? WARM : pathname === "/api/ollama/power" ? OFF : {};
      const text = JSON.stringify(reply);
      return { ok: true, status: 200, statusText: "", json: async () => JSON.parse(text), text: async () => text };
    };
    const panel = new ChatPanel(app, {});
    const posted = [];
    panel.panel = { webview: { postMessage: (m) => posted.push(m) }, visible: true };
    panel.ready = true;
    await panel.ollamaPower({ type: "ollamaPower" });
    assert.deepEqual(posted.filter((m) => m.type === "ollamaPowerState").pop(), { type: "ollamaPowerState", state: OFF });
    assert.ok(!asked.includes("GET /api/conversations/c1/warm-state"));
    await panel.ollamaPower({ type: "ollamaPower", on: false, model: "" });
    await tick();
    assert.ok(asked.includes("POST /api/ollama/power"));
    assert.ok(asked.includes("GET /api/conversations/c1/warm-state"));
    panel.subscriptions.forEach((s) => s.dispose && s.dispose());
  });
});

// --------------------------------------------------------------------------- //
// The chat box as the browser's (the owner, 2026-11-16): the mic on the text's line, the icons in the browser's order
// --------------------------------------------------------------------------- //

test("webview: the text and the mic on one line, then the row in the browser's order, Send last", () => {
  const chat = loadChat();
  const input = chat.byId("input");
  assert.ok(input.parentNode.classes.has("input-line") && input.parentNode.children.includes(chat.byId("mic")));
  const box = input.parentNode.parentNode;
  assert.deepEqual(box.children.map((c) => c.className), ["attachment-chips", "input-line", "input-footer"]);
  const [left, right] = box.children[2].children;
  const name = (node) => node.id || [...node.classes].find((c) => !["icon-button", "chip", "off"].includes(c));
  // WEB and Agents-W beside Agents-L, inside the box (the owner, 2026-12-09)
  assert.deepEqual(left.children.map(name).slice(0, 10), ["modelPill", "remoteSwitch",
    "plus-button", "slash-button", "gauge", "memoryClock", "webSwitch", "webAgents", "agents", "modelButton"]);
  // Files and images: one button (a small paperclip then a small camera), no separate paperclip
  assert.ok(!left.children.some((node) => node.classes.has("attach")));
  assert.deepEqual(right.children.map(name), ["mode", "send", "stop"]);
  // Send: grey with nothing to send, green with text, a red square (stop) while she works
  assert.ok(chat.byId("send").classes.has("is-empty"));
  input.value = "hello";
  chat.post({ type: "attached", files: [] });                    // any refresh of the button sees the text
  assert.ok(!chat.byId("send").classes.has("is-empty"));
  input.value = "";
  chat.post({ type: "busy", busy: true });
  assert.deepEqual([chat.byId("send").hidden, chat.byId("stop").hidden], [true, false]);
});

test("webview: WEB and Agents-W in the box: hidden until the engine answers, green, red, a click asks the extension", () => {
  const chat = loadChat();
  const web = chat.byId("webSwitch"), mcp = chat.byId("mcpSwitch"), pill = chat.byId("webAgents");
  assert.deepEqual([web.hidden, pill.hidden], [true, true]);
  assert.deepEqual({ ...chat.sent.find((m) => m.type === "webSwitches") }, { type: "webSwitches" });   // asked at once
  chat.post({ type: "webState", web: { shown: true, on: true, blocked: false, what: ["web_search"] },
    mcp: { shown: true, enabled: true, lit: false, what: [] } });
  assert.deepEqual([web.hidden, pill.hidden, web.classes.has("on"), mcp.classes.has("blocked")], [false, false, true, false]);
  assert.ok(pill.classes.has("idle"));
  assert.match(web.title, /web_search/);
  click(web);
  assert.deepEqual({ ...chat.sent.at(-1) }, { type: "webSwitches", action: "block", value: true });
  chat.post({ type: "webState", web: { shown: true, on: false, blocked: true, what: [] },
    mcp: { shown: true, enabled: false, lit: false, what: [] } });
  assert.deepEqual([web.classes.has("blocked"), web.classes.has("on"), mcp.classes.has("blocked")], [true, false, true]);
  assert.ok(pill.classes.has("blocked"));                         // the whole pill red, as Agents-L's
  click(mcp);
  assert.deepEqual({ ...chat.sent.at(-1) }, { type: "webSwitches", action: "mcp", value: true });
  chat.post({ type: "webState", web: { shown: true, blocked: false }, mcp: { shown: false } });   // not the owner
  assert.deepEqual([web.hidden, pill.hidden], [false, true]);
});

test("webview: Agents-W's caret opens the list of every web agent, asked with the state; the caret closes it again", () => {
  const chat = loadChat();
  const pill = chat.byId("webAgents");
  chat.post({ type: "webState", web: { shown: true }, mcp: { shown: true, enabled: true, lit: true, what: [], inUse: 1 } });
  const caret = pill.querySelector("web-caret");
  const list = pill.querySelector("web-agents-list");
  assert.deepEqual([list.hidden, caret.getAttribute("aria-expanded"), pill.classes.has("lit")], [true, "false", true]);
  assert.equal(pill.querySelector("web-count").textContent, "1");
  click(caret);
  assert.deepEqual({ ...chat.sent.at(-1) }, { type: "webSwitches", list: true });
  assert.deepEqual([list.hidden, caret.getAttribute("aria-expanded"), caret.title], [false, "true", "Hide the web agents"]);
  chat.post({ type: "webState", web: { shown: true }, mcp: { shown: true, enabled: true, lit: true, what: [], inUse: 1, now: 1000,
    agents: [{ id: "parallel", name: "Parallel Search", role: "search", reach: "https://search.example/mcp", state: "in_use",
      last_at: 990, doing: ["web_search"] },
    { id: "registry", name: "MCP registry", role: "registry", reach: "registry.example", state: "idle", last_at: null }] } });
  const rows = list.querySelectorAll("agents-item").map((li) => li.children.map((c) => c.textContent));
  assert.equal(list.children[0].textContent, "Web agents: the MCP servers of the Internet");
  assert.deepEqual(rows, [
    ["Parallel Search · web search", "https://search.example/mcp", "used 10s ago", "in use now", "Now: web_search"],
    ["MCP registry · finds MCP servers", "registry.example", "never used", "idle"],
  ]);
  chat.post({ type: "webState", web: { shown: true }, mcp: { shown: true, enabled: true, lit: false, what: [] } });
  assert.equal(list.querySelectorAll("agents-item").length, 2);  // a poll without the rows keeps the last ones
  click(caret);
  assert.deepEqual([list.hidden, caret.getAttribute("aria-expanded")], [true, "false"]);
});

"use strict";

/**
 * The Agents pill of the chat panel's box, as the browser's (the owner, 2026-11-16): the "agents" events of the engine
 * (engine/agents/runs/agent_runs.py) reach the webview through the same SSE stream; a reopened panel gets the current
 * list; the pill is grey at 0, green while agents run (their count expands and collapses the list, the elapsed times
 * tick), red while they are blocked (a click on "Agents": GET / PUT /api/system/agents-block), and grey again at the
 * end of the turn. media/chat.js is run in a vm context with a small fake DOM (no jsdom here).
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

const ENGINE_NOW = 1000;
const coder = { id: "a1", name: "coder #2", kind: "arena", task: "Fix the parser", started_at: ENGINE_NOW - 12, state: "running" };
const explorer = { id: "a2", name: "explorer", kind: "explorer", task: "Where is greet?", started_at: ENGINE_NOW - 3, state: "queued" };

test("render helpers: count text, rows with kind, elapsed against the engine clock, state", () => {
  assert.equal(R.agentsCountText(1), "1 agent");
  assert.equal(R.agentsCountText(4), "4 agents");
  const it = (text, params) => R.fill({ "{count} agents": "{count} agenti", running: "in esecuzione" }[text] || text, params);
  assert.equal(R.agentsCountText(2, it), "2 agenti");
  // panel clock 30 s ahead of the engine: offset 30
  const rows = R.agentRows([coder, explorer, null, { name: "no id" }], it, ENGINE_NOW + 30 + 65, 30);
  assert.deepEqual(rows.map((r) => [r.name, r.task, r.elapsed, r.state, r.stateKey]), [
    ["coder #2 · Arena attempt", "Fix the parser", "1m 17s", "in esecuzione", "running"],
    ["explorer", "Where is greet?", "1m 08s", "queued", "queued"],
  ]);
  assert.ok(Object.keys(R.AGENT_KIND_TEXTS).includes("best_of_n"));
});

// --------------------------------------------------------------------------- //
// Webview: a small fake DOM
// --------------------------------------------------------------------------- //

class Node {
  constructor(tag) {
    this.tagName = String(tag).toUpperCase(); this.children = []; this.parentNode = null; this.attrs = {};
    this.listeners = {}; this.classes = new Set(); this.hidden = false; this._text = ""; this.style = {}; this.dataset = {};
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
  set innerHTML(value) { this.children = []; this._text = ""; }
  append(...nodes) { for (const n of nodes) { n.parentNode = this; this.children.push(n); } }
  replaceChildren(...nodes) { this.children = []; this._text = ""; this.append(...nodes); }
  remove() { if (this.parentNode) this.parentNode.children = this.parentNode.children.filter((c) => c !== this); }
  setAttribute(name, value) { this.attrs[name] = String(value); }
  getAttribute(name) { return name in this.attrs ? this.attrs[name] : null; }
  addEventListener(type, handler) { (this.listeners[type] = this.listeners[type] || []).push(handler); }
  click() { for (const h of this.listeners.click || []) h({ type: "click", target: this, preventDefault() {} }); }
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
  let clock = (ENGINE_NOW + 30) * 1000;                 // the panel clock: 30 s ahead of the engine
  const intervals = new Map();
  let nextId = 1;
  class FakeDate extends Date { static now() { return clock; } }
  const nodes = {};
  const sent = [];
  for (const id of ["header", "log", "activity", "prompt", "composer", "agents"]) nodes[id] = new Node("div");
  nodes.agents.hidden = true;
  const windowListeners = {};
  const document = new Node("document");
  document.getElementById = (id) => nodes[id] || null;
  document.createElement = (tag) => new Node(tag);
  const window = {
    CarlEgidRender: R, CarlEgidMentions: {}, CarlEgidToolRows: {}, CarlEgidCodeRender: {}, CarlEgidIcons: {},
    addEventListener: (type, handler) => { (windowListeners[type] = windowListeners[type] || []).push(handler); },
  };
  const context = {
    window, document, Date: FakeDate, acquireVsCodeApi: () => ({ postMessage: (m) => sent.push(m), getState: () => null, setState() {} }),
    setInterval: (fn) => { const id = nextId++; intervals.set(id, fn); return id; },
    clearInterval: (id) => intervals.delete(id), setTimeout: () => 0, clearTimeout: () => {},
    requestAnimationFrame: () => 0, cancelAnimationFrame: () => {}, console,
  };
  vm.runInNewContext(SOURCE, context);
  const post = (data) => (windowListeners.message || []).forEach((h) => h({ data }));
  const box = nodes.agents;
  const snap = () => ({
    hidden: box.hidden,
    text: (box.querySelector("agents-text") || { textContent: "" }).textContent,
    expanded: (box.querySelector("agents-toggle") || { getAttribute: () => null }).getAttribute("aria-expanded"),
    rows: box.querySelectorAll("agents-item").map((li) => li.children.map((c) => c.textContent)),
    ticking: intervals.size > 0,
  });
  return {
    post, snap, box, sent,
    state: () => [...box.classes].filter((c) => c !== "agents").join(" "),
    pressBlock: () => box.querySelector("agents-switch").click(),
    advance: (ms) => { clock += ms; for (const fn of [...intervals.values()]) fn(); },
    agents: (list, engineNow = ENGINE_NOW) => post({ type: "event", event: { type: "agents", agents: list, count: list.length, now: engineNow } }),
    toggle: () => box.querySelector("agents-toggle").click(),
  };
}

test("webview: grey Agents pill at 0, count, expand, elapsed ticks, collapse, grey again at the end of the turn", () => {
  const chat = loadChat();
  chat.agents([]);
  assert.deepEqual([chat.snap().hidden, chat.snap().text, chat.snap().ticking, chat.state()], [false, "", false, "idle"]);
  assert.equal(chat.box.querySelector("agents-switch-text").textContent, "Agents-L");   // the local agents, as the browser's pill; always shown
  chat.agents([coder]);
  assert.deepEqual([chat.snap().hidden, chat.snap().text, chat.snap().expanded, chat.snap().rows, chat.state()],
    [false, "1 agent", "false", [], "lit"]);
  chat.agents([coder, explorer]);
  assert.equal(chat.snap().text, "2 agents");
  chat.toggle();
  assert.equal(chat.snap().expanded, "true");
  assert.deepEqual(chat.snap().rows, [
    ["coder #2 · Arena attempt", "Fix the parser", "12s", "running"],
    ["explorer", "Where is greet?", "3s", "queued"],
  ]);
  chat.advance(65000);                                   // the ticker updates the elapsed times
  assert.deepEqual(chat.snap().rows.map((r) => r[2]), ["1m 17s", "1m 08s"]);
  chat.agents([explorer], ENGINE_NOW + 65);
  assert.deepEqual([chat.snap().text, chat.snap().rows.length], ["1 agent", 1]);
  chat.toggle();
  assert.deepEqual([chat.snap().expanded, chat.snap().rows], ["false", []]);
  chat.agents([], ENGINE_NOW + 70);
  assert.deepEqual([chat.snap().hidden, chat.snap().text, chat.snap().ticking, chat.state()], [false, "", false, "idle"]);
  // A turn ending with agents still listed (stopped): back to the grey pill
  chat.agents([coder], ENGINE_NOW + 71);
  assert.equal(chat.snap().hidden, false);
  chat.post({ type: "turnEnd", ok: true, stopped: true });
  assert.deepEqual([chat.snap().hidden, chat.snap().text, chat.snap().ticking, chat.snap().rows], [false, "", false, []]);
});

test("webview: the caret is always there: with no agent at work it lists the agents ready to use and opens the Library", () => {
  const chat = loadChat();
  chat.agents([]);
  const toggle = chat.box.querySelector("agents-toggle");
  assert.ok(toggle, "the caret is shown with no agent at work");
  assert.deepEqual([chat.snap().text, toggle.title], ["", "Show the available agents"]);
  chat.toggle();
  assert.deepEqual({ ...chat.sent.at(-1) }, { type: "agentsAvailable" });
  assert.equal(chat.snap().expanded, "true");
  chat.post({ type: "agentsAvailable", builtIn: ["coder", "newcomer"], custom: [{ name: "helper", description: "Helps me" }], domain: [] });
  const list = chat.box.querySelector("agents-ready-list");
  assert.equal(list.children[0].textContent, "No agent at work now. Ready to use:");
  assert.deepEqual(chat.snap().rows, [["coder · built-in agent", "writes, runs, tests and fixes code"],
    ["newcomer · built-in agent", ""], ["helper · custom agent", "Helps me"]]);
  chat.box.querySelector("agents-library").click();
  assert.deepEqual({ ...chat.sent.at(-1) }, { type: "chatCommand", name: "library" });
  assert.equal(chat.snap().expanded, "false");
  chat.toggle();
  chat.post({ type: "agentsBlockState", state: { blocked: true } });
  assert.equal(chat.box.querySelector("agents-head").textContent, "Agents blocked: CarlEgid starts none until you unblock them.");
  chat.agents([coder]);                                  // agents start: the running list replaces the ready one
  assert.deepEqual([chat.snap().text, chat.snap().rows.length, chat.box.querySelector("agents-ready-list")], ["1 agent", 1, null]);
});

test("extension: the agents ready to use come from GET /api/agents (the chat's project too); a refused read: empty", async () => {
  const fake = createFakeVscode({ settings: { shareContext: false } });
  await withFakeVscode(fake.vscode, async () => {
    const { agentsAvailable } = require("../src/chat_message_requests");
    const asked = [], posted = [];
    let refuse = false;
    const panel = { post: (m) => posted.push(m), app: { conversationId: "c 1", client: { request: async (route) => {
      asked.push(route);
      if (refuse) throw new Error("403");
      return { enabled: true, built_in: ["coder"], agents: [{ name: "helper", description: "Helps", tools: [] }],
        domain_agents: [{ name: "law", label: "Law", description: "Laws" }] };
    } } } };
    await agentsAvailable(panel);
    assert.deepEqual(asked, ["/api/agents?conversation_id=c%201"]);
    assert.deepEqual(posted[0], { type: "agentsAvailable", builtIn: ["coder"], custom: [{ name: "helper", description: "Helps" }],
      domain: [{ name: "Law", description: "Laws" }] });
    refuse = true;
    await agentsAvailable(panel);
    assert.deepEqual(posted[1], { type: "agentsAvailable", builtIn: [], custom: [], domain: [], failed: true });
  });
});

test("webview: a click on Agents blocks / unblocks them (red), one request at a time; an older engine: allowed", () => {
  const chat = loadChat();
  chat.agents([]);
  chat.pressBlock();
  assert.deepEqual({ ...chat.sent.at(-1) }, { type: "agentsBlock", blocked: true });
  const before = chat.sent.length;
  chat.pressBlock();                                     // ignored until the engine answers
  assert.equal(chat.sent.length, before);
  chat.post({ type: "agentsBlockState", state: { blocked: true } });
  assert.equal(chat.state(), "blocked");
  assert.equal(chat.box.querySelector("agents-switch").getAttribute("aria-pressed"), "true");
  chat.agents([coder]);                                  // started before the block: counted, the pill stays red
  assert.deepEqual([chat.state(), chat.snap().text], ["blocked", "1 agent"]);
  chat.pressBlock();
  assert.deepEqual({ ...chat.sent.at(-1) }, { type: "agentsBlock", blocked: false });
  chat.post({ type: "agentsBlockState", state: null });
  assert.equal(chat.state(), "lit");
});

test("extension: the Agents pill reads and switches the block (GET / PUT /api/system/agents-block)", async () => {
  const fake = createFakeVscode({ settings: { shareContext: false } });
  await withFakeVscode(fake.vscode, async () => {
    const { agentsBlock } = require("../src/chat_message_requests");
    const asked = [];
    let blocked = false, refuse = false;
    const posted = [];
    const panel = { post: (m) => posted.push(m), app: { client: { request: async (route, options = {}) => {
      asked.push(`${options.method || "GET"} ${route}`);
      if (refuse && options.method === "PUT") throw new Error("refused");
      if (options.method === "PUT") blocked = options.body.blocked;
      return { blocked };
    } } } };
    await agentsBlock(panel, { type: "agentsBlock" });
    await agentsBlock(panel, { type: "agentsBlock", blocked: true });
    refuse = true;
    await agentsBlock(panel, { type: "agentsBlock", blocked: false });
    assert.deepEqual(asked, ["GET /api/system/agents-block", "PUT /api/system/agents-block", "PUT /api/system/agents-block",
      "GET /api/system/agents-block"]);
    assert.deepEqual(posted.map((m) => m.state), [{ blocked: false }, { blocked: true }, { blocked: true }]);
    assert.equal(posted[2].level, "warning");
    panel.app.client.request = async () => { throw new Error("404"); };       // an older engine: allowed, no notice
    await agentsBlock(panel, { type: "agentsBlock" });
    assert.deepEqual(posted.at(-1), { type: "agentsBlockState", state: null });
  });
});

// --------------------------------------------------------------------------- //
// Extension: the SSE events reach the panel; a reopened panel gets the current list
// --------------------------------------------------------------------------- //

function sse(events) {
  const text = events.map((e) => `data: ${JSON.stringify(e)}\n\n`).join("");
  return new ReadableStream({ start(c) { c.enqueue(new TextEncoder().encode(text)); c.close(); } });
}

function fakeEngine(events) {
  return async (url, options = {}) => {
    const { pathname } = new URL(url);
    if (pathname === "/api/chat") return { ok: true, status: 200, body: sse(events) };
    const reply = pathname === "/api/conversations" ? { id: "c1" } : { id: "c1" };
    const text = JSON.stringify(reply);
    return { ok: true, status: 200, statusText: "", json: async () => JSON.parse(text), text: async () => text };
  };
}

test("extension: agents events posted to the webview, kept for a reopened panel, cleared at the end", async () => {
  const fake = createFakeVscode({ settings: { shareContext: false } });
  const events = [
    { type: "conversation", conversation: { id: "c1" } },
    { type: "agents", agents: [coder], count: 1, now: ENGINE_NOW },
    { type: "agents", agents: [coder, explorer], count: 2, now: ENGINE_NOW + 1 },
    { type: "agents", agents: [explorer], count: 1, now: ENGINE_NOW + 2 },
    { type: "agents", agents: [], count: 0, now: ENGINE_NOW + 3 },
    { type: "done" },
  ];
  await withFakeVscode(fake.vscode, async () => {
    const { CarlEgidApp } = require("../src/app");
    const { ChatPanel } = require("../src/chat_panel");
    const app = new CarlEgidApp(fakeContext());
    app.client.fetchImpl = fakeEngine(events);
    app.workspaceFolder = () => "";
    const panel = new ChatPanel(app, {});
    const posted = [];
    panel.panel = { webview: { postMessage: (m) => posted.push(m) }, visible: true };
    panel.ready = true;
    const during = [];
    app.on("event", (event) => { if (event.type === "agents") during.push(app.agentsEvent()); });
    await app.send("Explore and fix");
    await tick();
    const sent = posted.filter((m) => m.type === "event" && m.event.type === "agents").map((m) => m.event.count);
    assert.deepEqual(sent, [1, 2, 1, 0]);
    assert.deepEqual(during.map((e) => e && e.agents.map((a) => a.id)), [["a1"], ["a1", "a2"], ["a2"], null]);
    assert.ok(during[1].now >= ENGINE_NOW + 1);
    assert.equal(app.agentsEvent(), null);                 // the turn is over
  });
});

test("the panel has the agents line under the input box", () => {
  const panel = fs.readFileSync(path.join(__dirname, "..", "src", "chat_panel.js"), "utf8");
  assert.ok(panel.indexOf('<div id="composer"></div>') < panel.indexOf('<div id="agents" class="agents" hidden></div>'));
  assert.ok(panel.indexOf('<div id="agents"') < panel.indexOf("</footer>"));
});

"use strict";

/**
 * The chat's permission mode in VS Code (engine/security/permissions/permission_modes.py): one chip cycled by a click
 * and by Shift+Tab (Ask -> Accept edits -> Plan, never "Approve everything"), followed from the chat, remembered with
 * PUT /api/permission-modes and sent with each turn as permission_mode.
 */

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const R = require("../lib/render");
const M = require("../lib/permission_mode");
const { createFakeVscode, withFakeVscode, fakeContext } = require("./fake_vscode");

const SOURCE = require("../lib/webview_scripts").CHAT_SCRIPTS.map((name) => fs.readFileSync(path.join(__dirname, "..", "media", name), "utf8")).join("\n");

test("helpers: the chat's mode and the panel options of a mode", () => {
  assert.deepEqual(M.EDITOR_MODES, ["ask", "accept_edits", "plan", "full", "auto"]);     // Claude Code's order
  assert.deepEqual(M.offeredModes(), ["ask", "accept_edits", "plan"]);                    // full and auto: off
  assert.deepEqual(M.offeredModes({ approveEverything: true }), ["ask", "accept_edits", "plan", "full"]);
  assert.deepEqual(M.offeredModes({ autoMode: true }), ["ask", "accept_edits", "plan", "auto"]);
  assert.equal(M.chatMode({ plan_mode: true, permission_mode: "accept_edits" }), "plan");
  assert.equal(M.chatMode({ plan_mode: false, permission_mode: "accept_edits" }), "accept_edits");
  assert.equal(M.chatMode({ permission_mode: "auto" }), "auto");
  assert.equal(M.chatMode({ permission_mode: "full" }), "ask");           // never remembered, never followed
  assert.equal(M.chatMode(null), "ask");
  assert.deepEqual(M.modeOptions("accept_edits"), { planMode: false, acceptEdits: true, fullAccess: false, autoMode: false });
  assert.deepEqual(M.modeOptions("plan"), { planMode: true, acceptEdits: false, fullAccess: false, autoMode: false });
  for (const mode of M.EDITOR_MODES) assert.equal(M.modeOf(M.modeOptions(mode)), mode);
});

test("webview: Approve everything only with its setting, Auto only when the engine offers it, in Claude Code's order", () => {
  const chat = loadChat();
  chat.post({ type: "init", strings: {}, options: { planMode: false, acceptEdits: false }, title: "CarlEgid", features: [] });
  let chip = chat.document.getElementById("mode");
  const labels = () => {
    chip.click();
    const shown = chat.document.body.querySelectorAll("menu-item").map((item) => item.querySelector("menu-label").textContent);
    chat.document.body.children = [];
    return shown;
  };
  assert.deepEqual(labels(), ["Ask", "Accept edits", "Plan"]);
  chat.post({ type: "init", strings: {}, options: { approveEverything: true }, title: "CarlEgid", features: ["auto_mode"] });
  chip = chat.document.getElementById("mode");                   // the composer is drawn again by init
  assert.deepEqual(labels(), ["Ask", "Accept edits", "Plan", "Approve everything", "Auto"]);
  const input = chat.document.getElementById("input");
  const seen = [];
  for (let i = 0; i < 5; i++) { input.dispatch("keydown", { key: "Tab", shiftKey: true }); seen.push(chip.dataset.mode); }
  assert.deepEqual(seen, ["accept_edits", "plan", "full", "auto", "ask"]);
  const sent = chat.posted.filter((m) => m.type === "options").map((m) => m.options.permissionMode);
  assert.deepEqual(sent.slice(-5), ["accept_edits", "plan", "full", "auto", "ask"]);
  // The setting switched off again: Approve everything is no longer offered, a chip left on it falls back to Ask
  chat.post({ type: "options", options: { approveEverything: false, fullAccess: true } });
  assert.equal(chip.dataset.mode, "ask");
});

// --------------------------------------------------------------------------- //
// The extension: followed from the chat, remembered, sent with the turn
// --------------------------------------------------------------------------- //

function fakeFetch(routes, calls) {
  return async (url, init = {}) => {
    const route = new URL(url).pathname;
    const body = init.body ? JSON.parse(init.body) : undefined;
    calls.push({ method: init.method || "GET", path: route, body });
    const found = routes.find(([pattern]) => pattern.test(route));
    const reply = found ? found[1](body) : {};
    if (route === "/api/chat") {
      const text = reply.events.map((event) => `data: ${JSON.stringify(event)}\n\n`).join("");
      return new Response(text, { status: 200, headers: { "Content-Type": "text/event-stream" } });
    }
    return new Response(JSON.stringify(reply), { status: 200, headers: { "Content-Type": "application/json" } });
  };
}

test("the panel follows the chat's accept_edits, a switch is PUT, and the turn sends permission_mode", async () => {
  const fake = createFakeVscode();
  const calls = [];
  const fetchImpl = fakeFetch([
    [/^\/api\/conversations\/c1$/, (body) => (body ? { id: "c1", ...body } : { id: "c1", plan_mode: false, permission_mode: "accept_edits", messages: [] })],
    [/^\/api\/permission-modes$/, (body) => ({ conversation_id: "c1", mode: body.mode })],
    [/^\/api\/chat$/, () => ({ events: [{ type: "conversation", conversation: { id: "c1" } }, { type: "done" }] })],
  ], calls);
  await withFakeVscode(fake.vscode, async () => {
    const { CarlEgidApp } = require("../src/app");
    const { ChatPanel } = require("../src/chat_panel");
    const context = fakeContext();
    context.state.set("carlegid.conversationId", "c1");
    const app = new CarlEgidApp(context);
    app.client.fetchImpl = fetchImpl;
    app.client.has = async () => true;
    const panel = new ChatPanel(app, {});
    panel.panel = { webview: { postMessage() {} }, visible: true, dispose() {} };
    panel.ready = true;
    const posted = [];
    panel.post = (message) => posted.push(message);
    assert.equal(app.permissionMode(), "ask");
    await panel.loadHistory();
    assert.equal(app.permissionMode(), "accept_edits");                // set in the web interface: followed here
    assert.ok(posted.some((m) => m.type === "options" && m.options.acceptEdits === true));

    // Shift+Tab in the panel went to Plan: the chat is told with PUT /api/permission-modes
    await panel.onMessage({ type: "options", options: { planMode: true, permissionMode: "plan" } });
    assert.deepEqual(calls.at(-1), { method: "PUT", path: "/api/permission-modes", body: { conversation_id: "c1", mode: "plan" } });
    assert.equal(app.permissionMode(), "plan");
    await panel.onMessage({ type: "options", options: { planMode: false, permissionMode: "accept_edits" } });
    assert.equal(app.permissionMode(), "accept_edits");

    await app.send("Rename the helper");
    const chat = calls.find((c) => c.path === "/api/chat");
    assert.deepEqual([chat.body.permission_mode, chat.body.plan_mode, chat.body.full_access], ["accept_edits", false, false]);
    // An approved plan runs in the mode under the plan, never in plan mode
    await app.setPermissionMode("plan");
    await app.send("1. a", { planApproved: true });
    const approved = calls.filter((c) => c.path === "/api/chat").at(-1);
    assert.deepEqual([approved.body.permission_mode, approved.body.plan_mode, approved.body.plan_approved], ["ask", false, true]);
    // "full" never goes out from the editor without carlegid.allowApproveEverything
    await app.setPermissionMode("full");
    assert.equal(app.permissionMode(), "ask");
    panel.dispose();
  });
});

test("with carlegid.allowApproveEverything the turn sends full (never PUT); auto is PUT and an engine without it leaves ask", async () => {
  const fake = createFakeVscode({ settings: { allowApproveEverything: true } });
  const calls = [];
  let autoOn = false;
  const fetchImpl = async (url, init = {}) => {
    const route = new URL(url).pathname;
    const body = init.body ? JSON.parse(init.body) : undefined;
    calls.push({ method: init.method || "GET", path: route, body });
    if (route === "/api/permission-modes" && body.mode === "auto" && !autoOn) {
      return new Response(JSON.stringify({ detail: "Auto mode is off" }), { status: 400, headers: { "Content-Type": "application/json" } });
    }
    if (route === "/api/chat") {
      const text = [{ type: "conversation", conversation: { id: "c1" } }, { type: "done" }].map((e) => `data: ${JSON.stringify(e)}\n\n`).join("");
      return new Response(text, { status: 200, headers: { "Content-Type": "text/event-stream" } });
    }
    return new Response(JSON.stringify(route === "/api/permission-modes" ? { mode: body.mode } : { id: "c1" }), { status: 200, headers: { "Content-Type": "application/json" } });
  };
  await withFakeVscode(fake.vscode, async () => {
    const { CarlEgidApp } = require("../src/app");
    const context = fakeContext();
    context.state.set("carlegid.conversationId", "c1");
    const app = new CarlEgidApp(context);
    app.client.fetchImpl = fetchImpl;
    app.client.has = async () => true;
    assert.equal(app.options().approveEverything, true);
    await app.setPermissionMode("full");
    assert.equal(app.permissionMode(), "full");
    assert.ok(!calls.some((c) => c.method === "PUT" && c.body.mode === "full"), "full is never remembered with the chat");
    await app.send("Refactor it");
    const turn = calls.filter((c) => c.path === "/api/chat").at(-1);
    assert.deepEqual([turn.body.permission_mode, turn.body.full_access], ["full", true]);

    await app.setPermissionMode("auto");                              // the engine has agent.auto_mode off: 400
    assert.equal(app.permissionMode(), "ask");
    autoOn = true;
    await app.setPermissionMode("auto");
    assert.equal(app.permissionMode(), "auto");
    await app.send("Rename it");
    const auto = calls.filter((c) => c.path === "/api/chat").at(-1);
    assert.deepEqual([auto.body.permission_mode, auto.body.full_access], ["auto", false]);
  });
});

// --------------------------------------------------------------------------- //
// The webview: the chip and Shift+Tab
// --------------------------------------------------------------------------- //

class Node {
  constructor(tag) {
    this.tagName = String(tag).toUpperCase(); this.children = []; this.parentNode = null; this.attrs = {}; this.id = "";
    this.listeners = {}; this.classes = new Set(); this.hidden = false; this._text = ""; this.style = {}; this.dataset = {};
    this.value = ""; this.title = "";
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
  insertAdjacentHTML() {}
  append(...nodes) { for (const n of nodes) { if (n && typeof n === "object") { n.parentNode = this; this.children.push(n); } } }
  prepend(...nodes) { this.append(...nodes); }
  replaceChildren(...nodes) { this.children = []; this._text = ""; this.append(...nodes); }
  getBoundingClientRect() { return { top: 0, bottom: 0, left: 0, right: 0, width: 0, height: 0 }; }
  remove() { if (this.parentNode) this.parentNode.children = this.parentNode.children.filter((c) => c !== this); }
  setAttribute(name, value) { this.attrs[name] = String(value); }
  getAttribute(name) { return name in this.attrs ? this.attrs[name] : null; }
  removeAttribute(name) { delete this.attrs[name]; }
  addEventListener(type, handler) { (this.listeners[type] = this.listeners[type] || []).push(handler); }
  dispatch(type, event) { for (const h of this.listeners[type] || []) h({ type, target: this, preventDefault() { event.prevented = true; }, ...event }); }
  click() { this.dispatch("click", {}); }
  focus() {}
  closest() { return null; }
  matches(selector) { return selector.split(",").some((s) => s.trim().split(".").filter(Boolean).every((c) => this.classes.has(c))); }
  find(predicate) {
    for (const child of this.children) {
      if (predicate(child)) return child;
      const found = child.find(predicate);
      if (found) return found;
    }
    return null;
  }
  querySelectorAll(selector) {
    const found = [];
    const walk = (node) => node.children.forEach((child) => { if (child.matches(selector)) found.push(child); walk(child); });
    walk(this);
    return found;
  }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
}

function loadChat() {
  const nodes = {};
  for (const id of ["header", "log", "activity", "prompt", "composer", "agents"]) nodes[id] = new Node("div");
  const windowListeners = {};
  const posted = [];
  const document = new Node("document");
  document.body = new Node("body");
  document.querySelectorAll = (selector) => document.body.querySelectorAll(selector);
  document.getElementById = (id) => nodes[id] || Object.values(nodes).map((root) => root.find((n) => n.id === id)).find(Boolean) || null;
  document.createElement = (tag) => new Node(tag);
  document.addEventListener = () => {};
  const window = {
    CarlEgidRender: R, CarlEgidMentions: {}, CarlEgidToolRows: {}, CarlEgidCodeRender: {}, CarlEgidIcons: {},
    innerWidth: 800, innerHeight: 600,
    addEventListener: (type, handler) => { (windowListeners[type] = windowListeners[type] || []).push(handler); },
  };
  const context = {
    window, document, Date, acquireVsCodeApi: () => ({ postMessage: (m) => posted.push(m), getState: () => null, setState() {} }),
    setInterval: () => 0, clearInterval: () => {}, setTimeout: () => 0, clearTimeout: () => {},
    requestAnimationFrame: () => 0, cancelAnimationFrame: () => {}, console,
  };
  vm.runInNewContext(SOURCE, context);
  const post = (data) => (windowListeners.message || []).forEach((h) => h({ data }));
  return { post, posted, nodes, document };
}

test("webview: the chip and Shift+Tab cycle Ask -> Accept edits -> Plan -> Ask and tell the extension", () => {
  const chat = loadChat();
  chat.post({ type: "init", strings: {}, options: { planMode: false, acceptEdits: false }, title: "CarlEgid" });
  const chip = chat.document.getElementById("mode");
  const input = chat.document.getElementById("input");
  assert.ok(chip && input);
  assert.equal(chip.dataset.mode, "ask");
  const modes = [];
  for (let i = 0; i < 3; i++) {
    const event = { key: "Tab", shiftKey: true };
    input.dispatch("keydown", event);
    assert.ok(event.prevented);
    modes.push(chip.dataset.mode);
  }
  assert.deepEqual(modes, ["accept_edits", "plan", "ask"]);
  const sent = chat.posted.filter((m) => m.type === "options").map((m) => m.options.permissionMode);
  assert.deepEqual(sent, ["accept_edits", "plan", "ask"]);
  // A click opens the three modes, each with what it does (a line under it, the full text on hover)
  chip.click();
  const items = chat.document.body.querySelectorAll("menu-item");
  assert.deepEqual(items.map((item) => item.querySelector("menu-label").textContent), ["Ask", "Accept edits", "Plan"]);
  assert.deepEqual(items.map((item) => item.querySelector("menu-detail").textContent),
    ["asks before every change", "edits files without asking", "read-only, proposes a plan"]);
  assert.ok(items.every((item) => item.title.length > 40));
  assert.ok(items[0].classes.has("active"));
  assert.equal(chip.dataset.mode, "ask");                         // nothing changes until a mode is chosen
  items[1].click();
  assert.equal(chip.dataset.mode, "accept_edits");
  assert.ok(chip.title.includes("Click to choose the mode"));
  assert.ok(chip.classes.has("accept-edits") && chip.textContent.includes("Accept edits"));
  // The extension says the chat is in plan mode (followed from the web interface): the chip shows it
  chat.post({ type: "options", options: { planMode: true, acceptEdits: false } });
  assert.equal(chip.dataset.mode, "plan");
});

// --------------------------------------------------------------------------- //
// "Plan mode is on": a change refused by the chat's plan mode (tool_result blocked "plan_mode")
// --------------------------------------------------------------------------- //

test("the plan-blocked card: two ways to go on and one to stay, every value escaped", () => {
  const html = R.renderPlanBlocked("<edit_file>");
  assert.ok(html.includes("&lt;edit_file&gt;") && !html.includes("<edit_file>"));
  assert.ok(html.includes('data-action="plan-exit" data-mode="accept_edits"') && html.includes('data-mode="ask"'));
  assert.ok(html.includes('data-action="plan-stay"'));
});

test("webview: a refusal of plan mode shows the card once; a click switches the chip and asks the extension to go on", () => {
  const chat = loadChat();
  chat.post({ type: "init", strings: {}, options: { planMode: true, acceptEdits: false }, title: "CarlEgid" });
  const prompt = chat.nodes.prompt;
  const refused = { type: "tool_result", call_id: "t1", name: "edit_file", output: "ERROR: ...", ok: false, blocked: "plan_mode" };
  chat.post({ type: "event", event: refused });
  chat.post({ type: "event", event: { ...refused, call_id: "t2" } });
  assert.equal(prompt.querySelectorAll("card-holder.plan-blocked").length, 1);
  assert.equal(prompt.hidden, false);
  chat.post({ type: "event", event: { ...refused, call_id: "t3", blocked: undefined } });   // any other failure: nothing
  const target = { dataset: { action: "plan-exit", mode: "accept_edits" }, closest: () => target };
  prompt.dispatch("click", { target });
  assert.equal(prompt.querySelectorAll("card-holder.plan-blocked").length, 0);
  assert.equal(chat.document.getElementById("mode").dataset.mode, "accept_edits");
  assert.equal(JSON.stringify(chat.posted.at(-1)), JSON.stringify({ type: "plan", action: "exit", mode: "accept_edits" }));
  assert.ok(!chat.posted.some((m) => m.type === "options" && m.options.permissionMode === "accept_edits"));  // the extension switches
  chat.post({ type: "event", event: { ...refused, call_id: "t4" } });       // no longer in plan mode: no card
  assert.equal(prompt.querySelectorAll("card-holder.plan-blocked").length, 0);
});

test("the extension: 'Turn off and go on' stops the plan turn, switches the chat's mode and queues the request again", async () => {
  const fake = createFakeVscode();
  const calls = [];
  const fetchImpl = fakeFetch([
    [/^\/api\/permission-modes$/, (body) => ({ conversation_id: "c1", mode: body.mode })],
    [/^\/api\/chat$/, () => ({ events: [{ type: "conversation", conversation: { id: "c1" } }, { type: "done" }] })],
  ], calls);
  await withFakeVscode(fake.vscode, async () => {
    const { CarlEgidApp } = require("../src/app");
    const { exitPlanMode } = require("../src/chat_message_requests");
    const context = fakeContext();
    context.state.set("carlegid.conversationId", "c1");
    const app = new CarlEgidApp(context);
    app.client.fetchImpl = fetchImpl;
    app.client.has = async () => true;
    await app.setPermissionMode("plan");
    let stopped = 0;
    app.turn = { stopping: false };                                   // a plan turn is running
    app.stop = async () => { stopped += 1; app.turn = null; app.emit("idle"); };
    app.whenIdle = async () => {};
    await exitPlanMode({ app }, "accept_edits");
    assert.equal(stopped, 1);
    assert.deepEqual(calls.filter((c) => c.path === "/api/permission-modes").at(-1).body, { conversation_id: "c1", mode: "accept_edits" });
    const chat = calls.find((c) => c.path === "/api/chat");
    assert.deepEqual([chat.body.permission_mode, chat.body.plan_mode], ["accept_edits", false]);
    assert.match(chat.body.message, /Plan mode is off now/);
    await exitPlanMode({ app }, "whatever");                          // anything else: Ask, never "full"
    assert.equal(app.permissionMode(), "ask");
  });
});

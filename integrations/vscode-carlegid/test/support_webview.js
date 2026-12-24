"use strict";

/**
 * The chat webview (media/chat*.js, lib/webview_scripts.js order) in a vm context with a small fake DOM, for the tests
 * of what it draws: loadWebview() -> {post(data), posted, log, byId, intervals}. Not a test file itself (no .test.js).
 * loadWebview({tools: true}) gives it the real tool libraries (lib/tool_rows.js, lib/code_render.js,
 * lib/tool_step_text.js) instead of stubs: the tool rows are drawn.
 */

const fs = require("fs");
const path = require("path");
const vm = require("vm");
const R = require("../lib/render");
const Days = require("../lib/day_divider");

const SOURCE = require("../lib/webview_scripts").CHAT_SCRIPTS
  .map((name) => fs.readFileSync(path.join(__dirname, "..", "media", name), "utf8")).join("\n");

class Node {
  constructor(tag) {
    this.tagName = String(tag).toUpperCase(); this.children = []; this.parentNode = null; this.attrs = {};
    this.listeners = {}; this.classes = new Set(); this.hidden = false; this._text = ""; this.style = {}; this.dataset = {};
    this.id = ""; this.title = ""; this.value = ""; this.src = ""; this.disabled = false;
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
  get lastElementChild() { return this.children[this.children.length - 1] || null; }
  /** In the page: under one of the webview's own elements (the log, the body...). */
  get isConnected() { let node = this; while (node.parentNode) node = node.parentNode; return Boolean(node.isRoot); }
  insertAdjacentHTML() {}
  adopt(n) {
    if (!(n instanceof Node)) { const text = new Node("#text"); text._text = String(n); return text; }
    n.remove();
    n.parentNode = this;
    return n;
  }
  append(...nodes) { for (const n of nodes) this.children.push(this.adopt(n)); }
  prepend(...nodes) { this.children.unshift(...nodes.map((n) => this.adopt(n))); }
  insertBefore(node, before) {
    const child = this.adopt(node);
    const index = this.children.indexOf(before);
    if (index < 0) this.children.push(child); else this.children.splice(index, 0, child);
  }
  replaceChildren(...nodes) { this.children = []; this._text = ""; this.append(...nodes); }
  getBoundingClientRect() { return { top: 0, bottom: 0, left: 0, right: 0, width: 0, height: 0 }; }
  remove() { if (this.parentNode) this.parentNode.children = this.parentNode.children.filter((c) => c !== this); this.parentNode = null; }
  setAttribute(name, value) { this.attrs[name] = String(value); }
  getAttribute(name) { return name in this.attrs ? this.attrs[name] : null; }
  removeAttribute(name) { delete this.attrs[name]; }
  addEventListener(type, handler) { (this.listeners[type] = this.listeners[type] || []).push(handler); }
  click() { (this.listeners.click || []).forEach((handler) => handler({ target: this, preventDefault() {}, stopPropagation() {} })); }
  focus() {}
  scrollIntoView() {}
  closest() { return null; }
  /** ".a.b", "a.b" or "a": every class named; a bare word is also a tag name ("button"). */
  matches(selector) {
    return selector.split(",").map((s) => s.trim()).some((s) => (/^\w+$/.test(s) && this.tagName === s.toUpperCase())
      || s.split(".").filter(Boolean).every((c) => this.classes.has(c)));
  }
  querySelectorAll(selector) {
    const found = [];
    const walk = (node) => node.children.forEach((child) => { if (child.matches(selector)) found.push(child); walk(child); });
    walk(this);
    return found;
  }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
}

function loadWebview({ lang = "en", face = "", tools = false, strings = {} } = {}) {
  const nodes = {};
  for (const id of ["header", "log", "activity", "prompt", "composer", "agents"]) nodes[id] = Object.assign(new Node("div"), { isRoot: true });
  const byId = (id) => {
    if (nodes[id]) return nodes[id];
    let found = null;
    const walk = (node) => node.children.forEach((child) => { if (!found && child.id === id) found = child; if (!found) walk(child); });
    Object.values(nodes).forEach(walk);
    return found;
  };
  const windowListeners = {};
  const posted = [];
  const document = new Node("document");
  document.documentElement = { lang };
  document.body = Object.assign(new Node("body"), { isRoot: true });
  if (face) document.body.dataset.face = face;       // the URI src/chat_panel.js puts on <body data-face>
  document.getElementById = byId;
  document.createElement = (tag) => new Node(tag);
  document.addEventListener = () => {};
  document.querySelectorAll = (selector) => document.body.querySelectorAll(selector);   // the menus (chat_base.js menu)
  const window = {
    CarlEgidRender: R, CarlEgidMentions: { parseMentions: () => [] }, CarlEgidToolRows: { rowsFromMessages: () => [] },
    CarlEgidCodeRender: {}, CarlEgidDayDivider: Days, CarlEgidIcons: new Proxy({}, { get: () => "<svg></svg>" }),
    innerHeight: 800, innerWidth: 600, addEventListener: (type, handler) => { (windowListeners[type] = windowListeners[type] || []).push(handler); },
  };
  if (tools) {
    Object.assign(window, { CarlEgidToolRows: require("../lib/tool_rows"), CarlEgidCodeRender: require("../lib/code_render"),
      CarlEgidToolStepText: require("../lib/tool_step_text") });
  }
  const intervals = [];               // [{handler, cleared}]: the periodic redraws the webview asked for
  const context = {
    window, document, Date, Intl, navigator: {}, getComputedStyle: () => ({ getPropertyValue: () => "" }),
    acquireVsCodeApi: () => ({ postMessage: (m) => posted.push(m), getState: () => null, setState() {} }),
    setInterval: (handler) => intervals.push({ handler, cleared: false }),
    clearInterval: (id) => { if (intervals[id - 1]) intervals[id - 1].cleared = true; },
    setTimeout: () => 0, clearTimeout: () => {},
    requestAnimationFrame: () => 0, cancelAnimationFrame: () => {}, console,
  };
  vm.runInNewContext(SOURCE, context);
  const post = (data) => (windowListeners.message || []).forEach((h) => h({ data }));
  post({ type: "init", strings, options: { model: "auto" }, efforts: [], verificationLevels: [], models: ["auto"], busy: false, features: [] });
  return { post, posted, byId, log: nodes.log, document, intervals, context };
}

module.exports = { loadWebview, Node };

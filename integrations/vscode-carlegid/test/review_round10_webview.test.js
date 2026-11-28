"use strict";

/**
 * Review round 10, chat webview (media/chat.js in a vm context with a small fake DOM): uploads matched by a key of
 * their own, not by their file name.
 */

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const R = require("../lib/render");

const SOURCE = require("../lib/webview_scripts").CHAT_SCRIPTS.map((name) => fs.readFileSync(path.join(__dirname, "..", "media", name), "utf8")).join("\n");

class Node {
  constructor(tag) {
    this.tagName = String(tag).toUpperCase(); this.children = []; this.parentNode = null; this.attrs = {};
    this.listeners = {}; this.classes = new Set(); this.hidden = false; this._text = ""; this.style = {}; this.dataset = {};
    this.id = ""; this.title = ""; this.value = ""; this.src = "";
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
  append(...nodes) {
    for (const n of nodes) {
      if (!(n instanceof Node)) { const text = new Node("#text"); text._text = String(n); this.children.push(text); continue; }
      n.parentNode = this; this.children.push(n);
    }
  }
  prepend(...nodes) { this.append(...nodes); }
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
  const nodes = {};
  for (const id of ["header", "log", "activity", "prompt", "composer", "agents"]) nodes[id] = new Node("div");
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
  document.getElementById = byId;
  document.createElement = (tag) => new Node(tag);
  document.addEventListener = () => {};
  const icons = new Proxy({}, { get: () => "<svg></svg>" });
  // Each pasted blob carries the data URL its reader gives back
  class FileReader { readAsDataURL(blob) { this.result = blob.dataUrl; this.onload(); } }
  const window = {
    CarlEgidRender: R, CarlEgidMentions: { parseMentions: () => [] }, CarlEgidToolRows: {}, CarlEgidCodeRender: {},
    CarlEgidIcons: icons, innerHeight: 800, addEventListener: (type, handler) => { (windowListeners[type] = windowListeners[type] || []).push(handler); },
  };
  const context = {
    window, document, Date, navigator: {}, FileReader, getComputedStyle: () => ({ getPropertyValue: () => "" }),
    acquireVsCodeApi: () => ({ postMessage: (m) => posted.push(m), getState: () => null, setState() {} }),
    setInterval: () => 0, clearInterval: () => {}, setTimeout: () => 0, clearTimeout: () => {},
    requestAnimationFrame: () => 0, cancelAnimationFrame: () => {}, console,
  };
  vm.runInNewContext(SOURCE, context);
  const post = (data) => (windowListeners.message || []).forEach((h) => h({ data }));
  post({ type: "init", strings: {}, options: { model: "auto" }, efforts: [], verificationLevels: [], models: ["auto"], busy: false, features: [] });
  return { post, posted, byId };
}

test("webview: two images pasted together get their own names and keys; each answer fills its own chip", () => {
  const chat = loadChat();
  const input = chat.byId("input");
  const item = (dataUrl) => ({ type: "image/png", getAsFile: () => ({ dataUrl }) });
  for (const handler of input.listeners.paste) {
    handler({ clipboardData: { items: [item("data:image/png;base64,QQ=="), item("data:image/png;base64,Qg==")] }, preventDefault() {} });
  }
  const uploads = chat.posted.filter((m) => m.type === "pasteImage");
  assert.equal(uploads.length, 2);
  assert.notEqual(uploads[0].name, uploads[1].name, "two images of one paste never share a name");
  assert.notEqual(uploads[0].key, uploads[1].key);
  // The second upload answers first; the first one fails
  chat.post({ type: "attached", key: uploads[1].key, files: [{ id: "B", name: uploads[1].name }] });
  chat.post({ type: "attached", key: uploads[0].key, files: [], failed: true });
  const chips = chat.byId("attachmentChips").querySelectorAll("attachment-chip");
  assert.equal(chips.length, 1);
  assert.equal(chips[0].title, uploads[1].name);
  assert.equal(chips[0].children[0].src, "data:image/png;base64,Qg==", "the chip keeps the preview of its own image");
  assert.ok(!chips[0].classes.has("uploading"));
});

"use strict";

// Node tests of agent_page.js (what runs inside a tab CarlEgid may use), against a fake document: stable refs and the
// cap of the snapshot, secret fields never read, the extension's own "this would submit / log in / pay" reading, and
// the refusal of committing actions and secret typing without the user's confirmation.

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const SOURCE = fs.readFileSync(path.join(__dirname, "..", "agent_page.js"), "utf8");

class FakeEvent { constructor(type) { this.type = type; } }

/** A tiny DOM: elements with attributes, a form, a value that records (or refuses) every read. */
function buildPage({ url = "https://shop.example/", title = "Shop", items = [] } = {}) {
  const reads = [];
  const events = [];
  const clicks = [];
  const forms = {};
  const elements = items.map((spec) => {
    const attrs = { ...(spec.attrs || {}) };
    let value = spec.value || "";
    const el = {
      tagName: spec.tag.toUpperCase(), dataset: {}, id: attrs.id || "", innerText: spec.text || "",
      labels: spec.label ? [{ innerText: spec.label }] : [], isContentEditable: false, disabled: false,
      getAttribute: (name) => (name in attrs ? attrs[name] : null),
      getBoundingClientRect: () => ({ width: spec.hidden ? 0 : 10, height: spec.hidden ? 0 : 10 }),
      closest: (selector) => (selector === "form" ? el.form : null),
      click: () => clicks.push(el.dataset.carlegidRef),
      focus: () => {},
      scrollIntoView: () => {},
      dispatchEvent: (event) => events.push([el.dataset.carlegidRef, event.type]),
    };
    Object.defineProperty(el, "value", {
      get() {
        reads.push(spec.name || spec.tag);
        if (spec.secretValue) throw new Error(`the value of ${spec.name} was read`);
        return value;
      },
      set(next) { value = next; },
    });
    el.currentValue = () => value;
    if (spec.form) {
      forms[spec.form] = forms[spec.form] || {
        dataset: {}, fields: [], attrs: spec.formAttrs || {}, submitted: 0,
        getAttribute(name) { return name in this.attrs ? this.attrs[name] : null; },
        querySelectorAll() { return this.fields; },
        requestSubmit() { this.submitted++; },
        get action() { return this.attrs.action ? `https://shop.example${this.attrs.action}` : ""; },
      };
      el.form = forms[spec.form];
      if (["input", "textarea", "select"].includes(spec.tag)) forms[spec.form].fields.push(el);
    } else {
      el.form = null;
    }
    return el;
  });
  const document = {
    title, body: { innerText: "Welcome to the shop" },
    querySelectorAll: () => elements,
    querySelector: (selector) => {
      const ref = /data-carlegid-ref="(e\d+)"/.exec(selector);
      return elements.find((el) => ref && el.dataset.carlegidRef === ref[1]) || null;
    },
    getElementById: () => null,
  };
  const context = {
    document, location: { href: url }, getComputedStyle: () => ({ visibility: "visible", display: "block" }),
    Event: FakeEvent, KeyboardEvent: FakeEvent, console,
  };
  context.globalThis = context;
  context.window = context;
  vm.runInNewContext(SOURCE, context);
  const inner = context.CarlEgidAgentPage;
  const plain = (value) => JSON.parse(JSON.stringify(value));        // objects of the page's realm, compared here
  const page = { snapshot: (...args) => plain(inner.snapshot(...args)), act: (...args) => plain(inner.act(...args)),
    secretKind: inner.secretKind };
  return { page, elements, reads, events, clicks, forms };
}

const LOGIN = [
  { tag: "input", name: "email", attrs: { type: "email", name: "email" }, label: "Email", form: "login", value: "me@x.org" },
  { tag: "input", name: "password", attrs: { type: "password", name: "pw" }, label: "Password", form: "login", secretValue: true },
  { tag: "button", name: "submit", text: "Continue", form: "login", formAttrs: { method: "post", action: "/session" } },
  { tag: "button", name: "buy", text: "Buy now", attrs: { type: "button" } },
  { tag: "input", name: "card", attrs: { type: "text", autocomplete: "cc-number" }, label: "Number", secretValue: true },
  { tag: "a", name: "link", text: "Products", attrs: { href: "/products" } },
  { tag: "input", name: "q", attrs: { type: "search", name: "q" }, form: "search" },
  { tag: "button", name: "go", text: "Go", form: "search", formAttrs: { method: "get" } },
];

test("snapshot: refs written into the elements, stable across snapshots, the list capped", () => {
  const { page, elements } = buildPage({ items: LOGIN });
  const first = page.snapshot(80, 3000);
  assert.deepEqual(first.elements.map((item) => item.ref), ["e1", "e2", "e3", "e4", "e5", "e6", "e7", "e8"]);
  assert.equal(elements[2].dataset.carlegidRef, "e3");
  const second = page.snapshot(80, 3000);
  assert.deepEqual(second.elements.map((item) => item.ref), first.elements.map((item) => item.ref));
  const capped = page.snapshot(3, 10);
  assert.equal(capped.elements.length, 3);
  assert.equal(capped.total, 8);
  assert.equal(capped.text, "Welcome to");
  assert.equal(first.elements[0].value, "me@x.org");
  assert.equal(first.elements[0].form, first.elements[2].form);
});

test("password and payment-card fields are never read, not even whether they are filled", () => {
  const { page, reads } = buildPage({ items: LOGIN });
  const shot = page.snapshot(80, 3000);
  assert.equal(shot.elements[1].value, "");
  assert.equal(shot.elements[4].value, "");
  assert.ok(!reads.includes("password") && !reads.includes("card"), reads.join(","));
  assert.equal(page.secretKind({ tagName: "INPUT", getAttribute: (n) => ({ type: "password" })[n] || null }), "password");
});

test("the extension's own reading: login form, purchase button, a search is not committing", () => {
  const { page } = buildPage({ items: LOGIN });
  const shot = page.snapshot(80, 3000);
  const commit = Object.fromEntries(shot.elements.map((item) => [item.ref, item.commit]));
  assert.equal(commit.e3, "login");
  assert.equal(commit.e4, "purchase");
  assert.equal(commit.e6, "");
  assert.equal(commit.e8, "");
});

test("a submit, a purchase or a log-in runs only with the user's confirmation", () => {
  const { page, clicks } = buildPage({ items: LOGIN });
  page.snapshot(80, 3000);
  const refused = page.act("e3", "click", "", false);
  assert.equal(refused.needs_confirmation, "login");
  assert.deepEqual(clicks, []);
  assert.equal(page.act("e4", "click", "", false).needs_confirmation, "purchase");
  assert.deepEqual(page.act("e3", "click", "", true), { ok: true });
  assert.deepEqual(clicks, ["e3"]);
  assert.deepEqual(page.act("e6", "click", "", false), { ok: true });       // a plain link needs nothing
});

test("Enter in a login field asks first; Enter in a search field submits the search", () => {
  const { page, forms } = buildPage({ items: LOGIN });
  page.snapshot(80, 3000);
  assert.equal(page.act("e1", "press", "Enter", false).needs_confirmation, "login");
  assert.equal(forms.login.submitted, 0);
  assert.deepEqual(page.act("e7", "press", "Enter", false), { ok: true });
  assert.equal(forms.search.submitted, 1);
  assert.deepEqual(page.act("e1", "press", "Enter", true), { ok: true });
  assert.equal(forms.login.submitted, 1);
});

test("typing into a secret field needs the confirmation; other fields are filled with input events", () => {
  const { page, elements, events } = buildPage({ items: LOGIN });
  page.snapshot(80, 3000);
  const refused = page.act("e2", "type", "hunter2", false);
  assert.equal(refused.needs_confirmation, "password");
  assert.equal(elements[1].currentValue(), "");
  assert.deepEqual(page.act("e2", "type", "hunter2", true), { ok: true });
  assert.equal(elements[1].currentValue(), "hunter2");
  assert.deepEqual(page.act("e1", "type", "you@x.org", false), { ok: true });
  assert.equal(elements[0].currentValue(), "you@x.org");
  assert.deepEqual(events.filter(([ref]) => ref === "e1").map(([, type]) => type), ["input", "change"]);
});

test("unknown and invalid refs are refused", () => {
  const { page } = buildPage({ items: LOGIN });
  page.snapshot(80, 3000);
  assert.match(page.act("e99", "click", "", true).error, /no element e99/);
  assert.match(page.act("a\"]", "click", "", true).error, /invalid ref/);
});

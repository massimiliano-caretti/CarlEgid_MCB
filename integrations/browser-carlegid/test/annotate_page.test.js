"use strict";

// Node tests of annotate_page.js against a small fake page (a test app): the element picked by a click resolves back
// to the same element, the snapshot is bounded, a field's value is never read, Escape cancels, and the page never
// receives the picking click.

const test = require("node:test");
const assert = require("node:assert/strict");
const Annotate = require("../annotate_page.js");

/** A tiny DOM tree from nested specs: [tag, {id, text, attrs, value}, children]. */
function buildDocument(spec) {
  const byId = {};
  const listeners = {};
  function make(item, parent) {
    const [tag, options = {}, kids = []] = item;
    const attrs = { ...(options.attrs || {}) };
    const el = {
      tagName: tag.toUpperCase(), id: options.id || "", parentElement: parent, children: [], style: {},
      getAttribute: (name) => (name in attrs ? attrs[name] : null),
    };
    if (options.value !== undefined) {
      Object.defineProperty(el, "value", { get() { throw new Error("a field's value was read"); } });
    }
    el.children = kids.map((kid) => make(kid, el));
    Object.defineProperty(el, "innerText", {
      get() { return [options.text || "", ...el.children.map((child) => child.innerText)].join(" ").trim(); },
    });
    el.children.forEach((child, index) => {
      child.previousElementSibling = el.children[index - 1] || null;
      child.nextElementSibling = el.children[index + 1] || null;
    });
    if (el.id) byId[el.id] = el;
    return el;
  }
  const root = make(spec, null);
  return {
    documentElement: root, getElementById: (id) => byId[id] || null,
    addEventListener: (type, fn) => { listeners[type] = fn; },
    removeEventListener: (type) => { delete listeners[type]; },
    fire: (type, event) => listeners[type] && listeners[type](event),
    listening: () => Object.keys(listeners),
  };
}

const APP = ["html", {}, [
  ["body", {}, [
    ["header", {}, [["h1", { text: "Test app" }]]],
    ["main", { id: "todo" }, [
      ["ul", {}, [
        ["li", { text: "Buy milk" }, [["button", { text: "Done", attrs: { "aria-label": "Mark milk done" } }]]],
        ["li", { text: "Write report" }, [["button", { text: "Done", attrs: { "aria-label": "Mark report done" } }]]],
        ["li", { text: "Call plumber" }, [["button", { text: "Done" }]]],
      ]],
      ["form", {}, [["input", { value: "secret", attrs: { type: "password", name: "pin" } }]]],
    ]],
    ["div", {}, [["p", { text: "x".repeat(5000) }]]],
  ]],
]];

function element(doc, ...path) {
  let node = doc.documentElement;
  for (const index of path) node = node.children[index];
  return node;
}

test("the picked element resolves back to itself, from the nearest id", async () => {
  const doc = buildDocument(APP);
  globalThis.document = doc;
  globalThis.prompt = () => "  This button does nothing  ";
  const target = element(doc, 0, 1, 0, 1, 0);           // the second "Done"
  const picking = Annotate.pick("Your comment");
  doc.fire("mouseover", { target });
  assert.equal(target.style.outline, "2px solid #c2410c");
  let prevented = 0;
  doc.fire("click", { target, preventDefault: () => prevented++, stopPropagation: () => prevented++ });
  const picked = await picking;
  assert.equal(prevented, 2);                             // the page never gets the picking click
  assert.equal(target.style.outline, "");
  assert.deepEqual(doc.listening(), []);
  assert.equal(picked.comment, "This button does nothing");
  const { locator } = picked.element;
  assert.equal(locator.anchor, "todo");
  assert.equal(locator.css, "#todo > ul:nth-of-type(1) > li:nth-of-type(2) > button:nth-of-type(1)");
  assert.equal(locator.verified, true);
  assert.equal(Annotate.resolve(doc, locator), target);
  assert.notEqual(Annotate.resolve(doc, locator), element(doc, 0, 1, 0, 0, 0));
  assert.equal(picked.element.attributes["aria-label"], "Mark report done");
  assert.equal(picked.element.context.container, "Write report Done");
});

test("without an id the path starts at the root; a changed page resolves to nothing", () => {
  const doc = buildDocument(APP);
  const target = element(doc, 0, 0, 0);                  // the h1
  const locator = Annotate.locatorOf(target);
  assert.equal(locator.anchor, "");
  assert.deepEqual(locator.path, [["body", 1], ["header", 1], ["h1", 1]]);
  assert.equal(Annotate.resolve(doc, locator), target);
  assert.equal(Annotate.resolve(doc, { ...locator, tag: "h2" }), null);
  assert.equal(Annotate.resolve(doc, { ...locator, path: [["body", 1], ["header", 2], ["h1", 1]] }), null);
});

test("the snapshot is bounded and never reads a field's value", () => {
  const doc = buildDocument(APP);
  const field = element(doc, 0, 1, 1, 0);
  const described = Annotate.describe(field);
  assert.equal(described.text, "");
  assert.deepEqual(described.attributes, { name: "pin", type: "password" });
  const long = Annotate.describe(element(doc, 0, 2, 0));
  assert.ok(long.text.length <= 200 && long.context.container.length <= 400);
});

test("Escape cancels and an empty comment sends nothing", async () => {
  const doc = buildDocument(APP);
  globalThis.document = doc;
  const cancelled = Annotate.pick("Your comment");
  doc.fire("keydown", { key: "Escape", preventDefault: () => {} });
  assert.equal(await cancelled, null);
  globalThis.prompt = () => "   ";
  const empty = Annotate.pick("Your comment");
  doc.fire("click", { target: element(doc, 0, 0, 0), preventDefault: () => {}, stopPropagation: () => {} });
  assert.equal(await empty, null);
});

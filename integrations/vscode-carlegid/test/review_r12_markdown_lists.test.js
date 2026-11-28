"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const R = require("../lib/render");

test("a loose ordered list (blank lines between items) stays one list", () => {
  const html = R.markdownLite("Steps:\n\n1. Read\n\n2. Change\n\n3. Test\n\nDone.");
  assert.equal((html.match(/<ol/g) || []).length, 1, html);
  assert.equal((html.match(/<li>/g) || []).length, 3, html);
  assert.ok(html.endsWith("<p>Done.</p>"), html);
});

test("a loose bullet list stays one list", () => {
  const html = R.markdownLite("- a\n\n- b\n\n- c");
  assert.equal((html.match(/<ul>/g) || []).length, 1, html);
});

test("an ordered list keeps its first number (interrupted by a code block)", () => {
  const html = R.markdownLite("1. one\n```\nx\n```\n2. two\n3. three");
  assert.ok(html.includes('<ol start="2">'), html);
  assert.ok(R.markdownLite("1. a\n2. b").startsWith("<ol><li>"));
});

test("a blank line followed by a paragraph or another list kind still closes the list", () => {
  const html = R.markdownLite("1. a\n\ntext\n\n- b");
  assert.equal(html, "<ol><li>a</li></ol><p>text</p><ul><li>b</li></ul>");
  // trailing blank lines at the end of a streaming answer
  assert.equal(R.markdownLite("1. a\n\n"), "<ol><li>a</li></ol>");
});

test("the code bar of a plan card is translated", () => {
  const t = (text, params) => R.fill({ Copy: "Copia" }[text] || text, params);
  const html = R.renderPlanCard({ id: "p", message_id: "m", text: "```\nx\n```" }, t);
  assert.ok(html.includes(">Copia<"), html);
});

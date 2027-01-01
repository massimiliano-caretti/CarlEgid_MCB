"use strict";

/** The answer renderer of the panel: links keep their address whole, markers in code and URLs are text. */

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const context = {};
for (const name of ["markdown_lite.js", "markdown.js"]) {         // the panel's order (panel.html)
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "..", name), "utf8"), context);
}
const render = context.renderMarkdown;

test("a link address with __ or * keeps its characters (no <strong> / <em> inside href)", () => {
  const html = render("See [the init](https://github.com/o/r/blob/main/pkg/__init__.py) and [x](https://h/a_b_c*d*)");
  assert.ok(html.includes('href="https://github.com/o/r/blob/main/pkg/__init__.py"'), html);
  assert.ok(html.includes('href="https://h/a_b_c*d*"'), html);
  assert.ok(!/href="[^"]*<(strong|em)>/.test(html), html);
});

test("formatting still applies around links and in the label", () => {
  const html = render("**bold** then [a **b**](https://example.com/x) and _it_");
  assert.ok(html.includes("<strong>bold</strong>"), html);
  assert.ok(html.includes('<a href="https://example.com/x" target="_blank" rel="noopener noreferrer">a <strong>b</strong></a>'), html);
  assert.ok(html.includes("<em>it</em>"), html);
});

test("code spans stay literal and a NUL in the answer cannot forge a placeholder", () => {
  assert.ok(render("`__init__`").includes("<code>__init__</code>"));
  const html = render("\u00000\u0000 `<b>`");
  assert.ok(!html.includes("\u0000"), JSON.stringify(html));
  assert.ok(html.includes("<code>&lt;b&gt;</code>"), html);
  assert.ok(!html.startsWith("<p><code>"), html);
});

test("only http(s) links become anchors; other markup is escaped", () => {
  const html = render('[x](javascript:alert(1)) <img src=x onerror="y">');
  assert.ok(!html.includes("<a "), html);
  assert.ok(!html.includes("<img"), html);
});

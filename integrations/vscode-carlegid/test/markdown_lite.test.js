"use strict";

// The shared Markdown renderer (lib/markdown_lite.js, the same file as the browser extension's markdown_lite.js):
// defaults (the VS Code chat) and the options each client uses to keep its own look.

const test = require("node:test");
const assert = require("node:assert/strict");
const M = require("../lib/markdown_lite");

const PANEL = { separator: "\n", underscore: true, italic: "word", tables: false, fences: "backticks", quoteGroups: false,
  underscoreRule: false, crLineEnds: false };

test("everything is escaped first and only http(s) links become anchors", () => {
  const html = M.render('<img src=x onerror="y"> [x](javascript:alert(1)) [ok](https://e.com/a_b)');
  assert.ok(!html.includes("<img"), html);
  assert.equal((html.match(/<a /g) || []).length, 1, html);
  assert.ok(html.includes('<a href="https://e.com/a_b" target="_blank" rel="noopener noreferrer">ok</a>'), html);
});

test("markers inside code spans and link addresses stay text; a NUL cannot forge a placeholder", () => {
  assert.equal(M.render("`a**b**` [l](https://h/x**y**)"),
    '<p><code>a**b**</code> <a href="https://h/x**y**" target="_blank" rel="noopener noreferrer">l</a></p>');
  assert.ok(!M.render("\u00000\u0000 `x`").includes("\u0000"));
});

test("the defaults: tables, ~~~ fences, grouped quotes, ___ rule, lone CR line ends, no separator", () => {
  assert.equal(M.render("| a | b |\n|---|---|\n| 1 | 2 |"),
    "<table><thead><tr><th>a</th><th>b</th></tr></thead><tbody><tr><td>1</td><td>2</td></tr></tbody></table>");
  assert.equal(M.render("~~~js\nx<1\n~~~"), "<pre><code>x&lt;1</code></pre>");
  assert.equal(M.render("> a\n> b"), "<blockquote>a<br>b</blockquote>");
  assert.equal(M.render("___"), "<hr>");
  assert.equal(M.render("a\rb"), "<p>a<br>b</p>");
  assert.equal(M.render("a*b*c and *it*"), "<p>a*b*c and <em>it</em></p>");
});

test("the panel options keep the browser extension's look", () => {
  assert.equal(M.render("| a |\n|---|", PANEL), "<p>| a |<br>|---|</p>");
  assert.equal(M.render("> a\n> b", PANEL), "<blockquote>a</blockquote>\n<blockquote>b</blockquote>");
  assert.equal(M.render("__s__ _e_ a*b*", PANEL), "<p><strong>s</strong> <em>e</em> a*b*</p>");
  assert.equal(M.render("~~~\nx\n~~~", PANEL), "<p>~~~<br>x<br>~~~</p>");
  assert.equal(M.render("- a\n- b", PANEL), "<ul>\n<li>a</li>\n<li>b</li>\n</ul>");
});

test("lists: a loose list stays one list, an ordered list keeps its first number", () => {
  assert.equal(M.render("1. a\n\n2. b"), "<ol><li>a</li><li>b</li></ol>");
  assert.equal(M.render("3. c"), '<ol start="3"><li>c</li></ol>');
  assert.equal(M.render("- a\n\ntext"), "<ul><li>a</li></ul><p>text</p>");
});

test("the callbacks draw links, code spans and code blocks", () => {
  const html = M.render("`f.py` [l](https://e.com)\n```py\n<x>\n```", {
    link: (url) => `<a data-href="${url}">`,
    codeSpan: (content) => `<kbd>${content}</kbd>`,
    codeBlock: (code, language) => `<pre data-l="${language}">${M.escapeHtml(code)}</pre>`,
  });
  assert.equal(html, '<p><kbd>f.py</kbd> <a data-href="https://e.com">l</a></p><pre data-l="py">&lt;x&gt;</pre>');
});

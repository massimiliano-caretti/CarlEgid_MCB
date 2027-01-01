"use strict";

// Code in the chat webview: the shared core (lib/code_render.js, identical to the web interface's copy) with the
// highlight.js the webview loads (media/highlight.min.js).

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const path = require("path");
const C = require("../lib/code_render");

const ROOT = path.join(__dirname, "..");
const hljs = new Function(`${fs.readFileSync(path.join(ROOT, "media", "highlight.min.js"), "utf8")};return hljs;`)();

test("the core is the same file as the web interface's", () => {
  const web = path.join(ROOT, "..", "..", "interface", "js", "utils", "code_render.js");
  assert.equal(fs.readFileSync(path.join(ROOT, "lib", "code_render.js"), "utf8"), fs.readFileSync(web, "utf8"));
});

test("the webview loads the core and highlight.js before chat.js", () => {
  const panel = fs.readFileSync(path.join(ROOT, "lib", "webview_scripts.js"), "utf8");
  assert.ok(panel.indexOf('"code_render.js"') < panel.indexOf('"chat.js"'));
  assert.ok(panel.indexOf('"highlight.min.js"') < panel.indexOf('"chat.js"'));
});

test("an edit becomes diff rows coloured with the file's language", () => {
  const view = C.toolCodeView("edit_file", { path: "calc.py", old_text: "def add(a, b):\n    return a", new_text: "def add(a, b):\n    return a + b" });
  assert.equal(view.language, "python");
  assert.deepEqual(C.diffStats(view.files), { added: 1, removed: 1 });
  const rows = C.viewRows(view);
  assert.deepEqual(rows.map((row) => row.type), ["context", "removed", "added"]);
  C.colourRows(hljs, rows, view.language);
  assert.match(rows[0].html, /<span class="hljs-keyword">def<\/span>/);
  assert.ok(rows.every((row) => typeof row.html === "string"));
});

test("the real diff of an edit result replaces the one of the arguments, not when it was cut short", () => {
  const output = "File edited: calc.py (+0 lines)\n--- a/calc.py\n+++ b/calc.py\n@@ -7,2 +7,2 @@\n def add(a, b):\n-    return a\n+    return a + b\n";
  const files = C.resultDiff("edit_file", output);
  const rows = C.viewRows({ kind: "diff", files });
  assert.equal(rows[0].kind, "hunk");
  assert.equal(rows[0].text, "@@ -7,2 +7,2 @@");
  assert.deepEqual(rows.slice(1).map((row) => [row.oldNo, row.newNo]), [[7, 7], [8, null], [null, 8]]);
  assert.equal(C.resultDiff("edit_file", "--- a/x\n+++ b/x\n@@ -1,9 +1,9 @@\n a\n... (30 diff lines omitted)"), null);
});

test("written files and commands", () => {
  const file = C.toolCodeView("write_file", { path: "page.html", content: "<p>hi</p>\n" });
  assert.equal(file.kind, "file");
  assert.equal(file.language, "xml");
  assert.deepEqual(C.diffStats([{ hunks: C.buildHunks(C.lineDiff("", file.code), -1) }]), { added: 1, removed: 0 });
  assert.equal(C.toolCodeView("run_shell", { command: "ls" }).language, "bash");
  assert.equal(C.toolCodeView("python_session", { code: "1" }).language, "python");
  assert.equal(C.toolCodeView("read_file", { path: "a.py" }), null);
});

test("highlighted HTML never carries markup of the input", () => {
  const evil = '<img src=x onerror="alert(1)">';
  const lines = C.highlightLines(hljs, [evil, "</span><script>"], "xml");
  assert.ok(lines.every((line) => !line.includes("<img") && !line.includes("<script")));
  const forged = C.splitHighlightedLines('<span class="a" onmouseover="x">t</span><b>');
  assert.ok(!forged[0].includes("<span") && !forged[0].includes("<b>"));
});

test("terminal colours of an output", () => {
  const segments = C.ansiSegments("\u001b[31mFAILED\u001b[0m\n\u001b[1;32m3 passed\u001b[22m\u001b[39m");
  assert.deepEqual(segments.map((s) => [s.text, s.classes]), [["FAILED", ["ansi-fg-red"]], ["\n", []], ["3 passed", ["ansi-bold", "ansi-fg-green"]]]);
  assert.equal(C.stripAnsi("a\u001b[2K\rb"), "b");
  // A progress line ending with a carriage return keeps what it shows (nothing was written over it)
  assert.equal(C.stripAnsi("Downloading 100%\r"), "Downloading 100%");
  assert.equal(C.stripAnsi("10%\r50%\r100%\r\nDone"), "100%\nDone");
});

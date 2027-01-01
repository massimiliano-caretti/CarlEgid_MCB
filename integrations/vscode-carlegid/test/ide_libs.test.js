"use strict";

/**
 * Pure parts of the IDE-parity features: inline completion window / cache (lib/completion.js), @ mentions
 * (lib/mentions.js) and live diff previews of streamed edit tool calls (lib/live_edits.js).
 */

const test = require("node:test");
const assert = require("node:assert/strict");
const C = require("../lib/completion");
const M = require("../lib/mentions");
const L = require("../lib/live_edits");
const H = require("../lib/hunks");

// ------------------------------------------------------------------ completion
test("completion window: only what is needed, cut at line boundaries", () => {
  const text = `${"x = 1\n".repeat(1000)}def f(a):\n    return \n${"y = 2\n".repeat(1000)}`;
  const offset = text.indexOf("return ") + "return ".length;
  const { prefix, suffix } = C.windowAround(text, offset, { prefixChars: 100, suffixChars: 50 });
  assert.ok(prefix.length <= 100 && prefix.endsWith("    return ") && /^(x = 1\n|def)/.test(prefix), prefix);
  assert.ok(suffix.length <= 50 && suffix.startsWith("\n") && suffix.endsWith("\n"));
  const small = C.windowAround("abc", 1);
  assert.deepEqual(small, { prefix: "a", suffix: "bc" });
});

test("completion is not asked inside a word, before code or in an empty file", () => {
  assert.equal(C.shouldComplete("def f(", ")\n"), true);
  assert.equal(C.shouldComplete("    ret", "urn x\n"), false);
  assert.equal(C.shouldComplete("x = ", "foo(1)\n"), false);
  assert.equal(C.shouldComplete("", ""), false);
  assert.equal(C.shouldComplete("if x:\n    ", "\n"), true);
});

test("completion cache: exact hit and typed-ahead remainder", () => {
  const cache = new C.CompletionCache(2);
  cache.put("def add(a, b):\n    ", "\n", "return a + b");
  assert.equal(cache.get("def add(a, b):\n    ", "\n"), "return a + b");
  assert.equal(cache.get("def add(a, b):\n    ret", "\n"), "urn a + b");      // the user types the suggestion
  assert.equal(cache.get("def add(a, b):\n    x", "\n"), null);               // diverged
  cache.put("a", "", "1");
  cache.put("b", "", "2");
  assert.equal(cache.get("def add(a, b):\n    ", "\n"), null);                // LRU evicted
});

test("related snippets stay within the budget", () => {
  const related = C.relatedSnippets([{ path: "a.py", text: "a".repeat(1000) }, { path: "b.py", text: "  " }, { path: "c.py", text: "c".repeat(1000) }], 1200, 2);
  assert.deepEqual(related.map((r) => [r.path, r.text.length]), [["a.py", 1000], ["c.py", 200]]);
  assert.ok(Object.keys(C.REASON_TEXTS).includes("would_evict"));
});

// ------------------------------------------------------------------ mentions
test("mention at the caret: kinds, then values", () => {
  assert.deepEqual(M.mentionAt("look at @fi", 11), { start: 8, end: 11, kind: null, query: "fi" });
  assert.deepEqual(M.mentionAt("see @file:src/ap", 16), { start: 4, end: 16, kind: "file", query: "src/ap" });
  assert.equal(M.mentionAt("mail me@example", 15), null);
  assert.equal(M.mentionAt("@problems:x", 11), null);
  assert.deepEqual(M.kindSuggestions("f").map((k) => k.kind), ["file", "folder"]);
  assert.equal(M.formatMention("file", "my notes.md"), '@file:"my notes.md"');
  assert.equal(M.formatMention("git-diff"), "@git-diff");
});

test("mentions of a message: parsed in order, unique, punctuation trimmed", () => {
  const text = 'fix @file:src/app.py and @file:"my notes.md", see @problems. Also @git-diff, @problems and @symbol:Parser.parse!';
  assert.deepEqual(M.parseMentions(text), [
    { kind: "file", value: "src/app.py" }, { kind: "file", value: "my notes.md" }, { kind: "problems", value: "" },
    { kind: "git-diff", value: "" }, { kind: "symbol", value: "Parser.parse" }]);
  assert.deepEqual(M.parseMentions("email a@b.c and @terminalx"), []);
});

test("context cards are capped per block and in total", () => {
  const cards = M.contextCards([
    { kind: "file", label: "a.py", text: "a\n".repeat(6000) },        // 12000 chars -> cut at 8000
    { kind: "problems", label: "", text: "" },                         // empty: dropped
    { kind: "file", label: "b.py", text: "b".repeat(20000) },
    { kind: "terminal", label: "", text: "t".repeat(5000) },
  ], { ...M.LIMITS, totalChars: 17000 });
  assert.deepEqual(cards.map((c) => [c.mention, c.text.length, Boolean(c.truncated)]),
    [["file", 8000, true], ["file", 8000, true], ["terminal", 1000, true]]);
  assert.equal(cards[0].kind, "context");
  assert.ok(cards[0].text.endsWith("\n"));
});

test("problems, folders and terminal output are formatted compactly", () => {
  const text = M.formatProblems([{ file: "a.py", line: 3, severity: "warning", message: "w" },
    { file: "b.py", line: 1, severity: "error", message: "boom\nmore", source: "pyright" }]);
  assert.equal(text, "b.py:1 [error] boom (pyright)\na.py:3 [warning] w");
  assert.equal(M.formatFolder(["b", "a", "a"], 1), "a\n… 1 more files");
  assert.equal(M.cleanTerminal("\u001b]633;A\u0007\u001b[32mok\u001b[0m\r\nprogress 10%\rprogress 100%\n"), "ok\nprogress 10%\nprogress 100%\n");
  assert.deepEqual(M.rankPaths(["src/app.py", "tests/test_app.py", "app.py", "lib/x.js"], "app"), ["app.py", "src/app.py", "tests/test_app.py"]);
});

// ------------------------------------------------------------------ live edits
test("live preview of edit_file / multi_edit / write_file follows the engine's replacement rules", () => {
  const current = "def add(a, b):\n    return a + b\n\n\ndef sub(a, b):\n    return a - b\n";
  const edited = L.preview("edit_file", { path: "app.py", old_text: "return a + b", new_text: "return b + a" }, current);
  assert.equal(edited.proposed, current.replace("a + b", "b + a"));
  assert.deepEqual(edited.hunks, H.computeHunks(current, edited.proposed));
  assert.equal(edited.hunks.length, 1);
  // ambiguous fragment: the engine would refuse it (or use its tolerant match) -> no preview
  assert.equal(L.preview("edit_file", { path: "app.py", old_text: "(a, b)", new_text: "(x, y)" }, current), null);
  assert.ok(L.preview("edit_file", { path: "app.py", old_text: "(a, b)", new_text: "(x, y)", replace_all: true }, current).proposed.includes("sub(x, y)"));
  // several edits in order; one failing edit -> no preview
  const multi = L.proposedText("multi_edit", { path: "app.py", edits: [{ old_text: "add", new_text: "plus" }, { old_text: "sub", new_text: "minus" }] }, current);
  assert.ok(multi.startsWith("def plus") && multi.includes("def minus"));
  assert.equal(L.proposedText("multi_edit", { path: "app.py", edits: [{ old_text: "add", new_text: "plus" }, { old_text: "nope", new_text: "x" }] }, current), null);
  // anchored HEAD[upto]TAIL
  const upto = L.proposedText("edit_file", { old_text: "def sub(a, b):[upto]return a - b\n", new_text: "def sub(a, b):\n    return b - a\n" }, current);
  assert.ok(upto.endsWith("def sub(a, b):\n    return b - a\n"));
  // CRLF files keep their endings
  const crlf = "a\r\nb\r\n";
  assert.equal(L.proposedText("edit_file", { old_text: "a\nb", new_text: "a\nB" }, crlf), "a\r\nB\r\n");
  // new file
  const created = L.preview("write_file", { path: "new.py", content: "x = 1\n" }, null);
  assert.deepEqual(created.hunks.map((h) => [h.old_lines, h.new_lines]), [[0, 1]]);
  assert.equal(L.preview("run_shell", { command: "ls" }, current), null);
  const markers = L.markers(edited.hunks);
  assert.deepEqual(markers, [{ line: 1, removedLines: 1, removed: ["    return a + b"], added: ["    return b + a"] }]);
});

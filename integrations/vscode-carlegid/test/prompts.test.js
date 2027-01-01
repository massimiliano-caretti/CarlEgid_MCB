"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const P = require("../lib/prompts");

test("code action requests carry file, lines, selection and diagnostics", () => {
  const text = P.buildActionPrompt("refactor", { file: "src/app.py", language: "python", selection: "def f():\n    return 1",
    startLine: 10, endLine: 11, diagnostics: [{ file: "src/app.py", line: 11, severity: "warning", message: "unused", source: "ruff" }] });
  assert.ok(text.startsWith(P.ACTIONS.refactor));
  assert.ok(text.includes("File: src/app.py (lines 10-11)"));
  assert.ok(text.includes("```python\ndef f():\n    return 1\n```"));
  assert.ok(text.includes("- src/app.py:11 [warning] unused (ruff)"));
  assert.throws(() => P.buildActionPrompt("format", {}));
});

test("a selection containing a fence and a huge selection stay well formed", () => {
  const text = P.buildActionPrompt("explain", { file: "a.md", selection: "```js\nx\n```" });
  assert.ok(text.includes("````\n```js\nx\n```\n````"));
  const long = P.buildActionPrompt("bugs", { file: "a.py", selection: "x".repeat(P.MAX_SELECTION_CHARS + 50) });
  assert.ok(long.includes("(selection truncated)"));
});

test("workspace verification and test runs never ask to change files", () => {
  assert.ok(P.workspaceVerificationPrompt("/proj").includes("Do not change any file"));
  assert.ok(P.runTestsPrompt(["t::a", "t::b"]).includes("- t::a\n- t::b"));
  assert.ok(P.runTestsPrompt([]).includes("run_tests"));
});

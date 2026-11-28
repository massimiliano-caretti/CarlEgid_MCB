"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const { buildActionPrompt } = require("../lib/prompts");

test("the fence around a selection is longer than any backtick run inside it", () => {
  const selection = "Docs:\n````md\n```py\nx = 1\n```\n````";
  const prompt = buildActionPrompt("explain", { file: "README.md", language: "markdown", selection });
  const fence = prompt.match(/\n(`{3,})markdown\n/)[1];
  assert.ok(fence.length >= 5, prompt);
  assert.ok(prompt.endsWith(`\n${fence}`));
  // a plain selection keeps the usual three backticks
  assert.ok(buildActionPrompt("explain", { selection: "x = 1", language: "python" }).includes("\n```python\nx = 1\n```"));
});

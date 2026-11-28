"use strict";

// ask_user options in the chat panel: buttons that send the option; previews (agent.ask_user_previews) under them.

const test = require("node:test");
const assert = require("node:assert/strict");
const R = require("../lib/render");

test("ask_user options without previews are plain chips", () => {
  const html = R.renderAttachment({ kind: "choices", options: ["Grid", "List"] });
  assert.ok(html.includes('data-action="suggestion"') && html.includes('data-text="Grid"') && html.includes('data-text="List"'));
  assert.ok(!html.includes("choice-preview"));
  assert.equal(R.renderAttachment({ kind: "choices", options: [] }), "");
});

test("ask_user previews are escaped and shown under their own option", () => {
  const html = R.renderAttachment({ kind: "choices", options: ["Grid", "List"], previews: ["<div class=grid>", ""] });
  assert.equal((html.match(/choice-preview/g) || []).length, 1);
  assert.ok(html.includes("&lt;div class=grid&gt;") && !html.includes("<div class=grid>"));
  assert.ok(html.indexOf('data-text="Grid"') < html.indexOf("choice-preview"));
});

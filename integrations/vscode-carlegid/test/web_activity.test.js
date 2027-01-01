"use strict";

// The WEB status bar item (src/web_activity.js): green while CarlEgid uses the Internet, the tooltip says what.
const test = require("node:test");
const assert = require("node:assert");
const { createFakeVscode, withFakeVscode } = require("./fake_vscode");

const t = (text, params) => (params ? text.replace("{what}", params.what) : text);

test("on while active or just ended, with what it uses", () => {
  withFakeVscode(createFakeVscode(), () => {
    const { webParts } = require("../src/web_activity");
    assert.deepEqual(webParts({ active: true, recent: true, what: ["web_search", "it.wikipedia.org"] }, t),
      { on: true, tooltip: "CarlEgid is using the Internet: web_search, it.wikipedia.org" });
    assert.equal(webParts({ active: false, recent: true, what: [] }, t).on, true);
    assert.deepEqual(webParts({ active: false, recent: false, what: [] }, t),
      { on: false, tooltip: "CarlEgid is not using the Internet" });
    assert.equal(webParts(null, t).on, false);
  });
});

test("MCP-W: the dot before its name, as in the browser (the owner, 2026-11-16)", () => {
  withFakeVscode(createFakeVscode(), () => {
    const { mcpParts } = require("../src/web_activity");
    assert.equal(mcpParts({ mcp_enabled: true, mcp: { recent: true, what: ["fetch"] } }, t).text, "$(plug) $(circle-filled) MCP-W");
    assert.equal(mcpParts({ mcp_enabled: true, mcp: { recent: false } }, t).text, "$(plug) $(circle-outline) MCP-W");
  });
});

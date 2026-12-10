"use strict";

/**
 * The WEB and Agents-W buttons of the panel's box (src/web_switches.js, the owner 2026-12-09): the engine's answers
 * become the buttons' state; a click switches through the same routes as the browser's buttons.
 */

const test = require("node:test");
const assert = require("node:assert/strict");
const { webState, webSwitches } = require("../src/web_switches");

test("the owner's view: WEB in use, Agents-W allowed and idle", () => {
  const state = webState({ recent: true, what: ["web_search"], blocked: false, mcp_enabled: true, mcp: { recent: false } });
  assert.deepEqual(state, { web: { shown: true, on: true, blocked: false, what: ["web_search"] },
    mcp: { shown: true, enabled: true, lit: false, what: [], inUse: 0 } });
});

test("Agents-W's number: the web agents IN USE, read only while it is green; none while none works", async () => {
  const agents = { agents: [{ id: "search", state: "in_use" }, { id: "registry", state: "idle" }] };
  const lit = fakePanel({ "GET /api/system/network": { blocked: false, mcp_enabled: true, mcp: { recent: true } },
    "GET /api/system/mcp-web": agents });
  await webSwitches(lit.panel, {});
  assert.deepEqual([lit.posted[0].mcp.lit, lit.posted[0].mcp.inUse], [true, 1]);
  const idle = fakePanel({ "GET /api/system/network": { blocked: false, mcp_enabled: true, mcp: { recent: false } },
    "GET /api/system/mcp-web": agents });
  await webSwitches(idle.panel, {});
  assert.equal(idle.posted[0].mcp.inUse, 0);
  assert.ok(!idle.calls.some((call) => call[1] === "/api/system/mcp-web"));      // an idle box costs no request
});

test("blocked: WEB red and not green; Agents-W off is never lit", () => {
  const state = webState({ recent: true, blocked: true, mcp_enabled: false, mcp: { active: true } });
  assert.deepEqual([state.web.on, state.web.blocked, state.mcp.enabled, state.mcp.lit], [false, true, false, false]);
});

test("not the owner: only the block, no Agents-W; an engine without the routes: no button", () => {
  assert.deepEqual(webState(null, { blocked: true }), { web: { shown: true, on: false, blocked: true, what: [] }, mcp: { shown: false } });
  assert.deepEqual(webState(null, null).web.shown, false);
});

function fakePanel(answers) {
  const calls = [], posted = [];
  const client = { request: async (route, options = {}) => {
    calls.push([options.method || "GET", route, options.body]);
    const answer = answers[`${options.method || "GET"} ${route}`];
    if (answer instanceof Error) throw answer;
    return answer;
  } };
  return { panel: { app: { client }, post: (m) => posted.push(m) }, calls, posted };
}

test("a click on WEB blocks through PUT /api/system/network-block, then the state is read again", async () => {
  const { panel, calls, posted } = fakePanel({ "GET /api/system/network": { blocked: true, mcp_enabled: true } });
  await webSwitches(panel, { action: "block", value: true });
  assert.deepEqual(calls, [["PUT", "/api/system/network-block", { blocked: true }], ["GET", "/api/system/network", undefined]]);
  assert.equal(posted[0].type, "webState");
  assert.equal(posted[0].web.blocked, true);
});

test("a click on Agents-W switches it; a refused switch is a warning with the state the engine kept", async () => {
  const { panel, calls, posted } = fakePanel({ "PUT /api/system/mcp-web": new Error("not allowed"),
    "GET /api/system/network": { blocked: false, mcp_enabled: true } });
  await webSwitches(panel, { action: "mcp", value: false });
  assert.deepEqual(calls[0], ["PUT", "/api/system/mcp-web", { enabled: false }]);
  assert.deepEqual([posted[0].mcp.enabled, posted[0].text, posted[0].level], [true, "not allowed", "warning"]);
});

test("not the owner: the network view is refused, the block is read instead", async () => {
  const { panel, calls, posted } = fakePanel({ "GET /api/system/network": new Error("403"),
    "GET /api/system/network-block": { blocked: false } });
  await webSwitches(panel, {});
  assert.deepEqual(calls.map((c) => c[1]), ["/api/system/network", "/api/system/network-block"]);
  assert.deepEqual([posted[0].web.shown, posted[0].mcp.shown], [true, false]);
});

test("Agents-W's open list ({list: true}): every web agent with the engine clock, read even while idle", async () => {
  const agents = [{ id: "parallel", name: "Parallel Search", state: "idle" }];
  const { panel, calls, posted } = fakePanel({
    "GET /api/system/network": { blocked: false, mcp_enabled: true, mcp: { recent: false } },
    "GET /api/system/mcp-web": { now: 1234, agents } });
  await webSwitches(panel, { list: true });
  assert.deepEqual(calls.map((c) => c[1]), ["/api/system/network", "/api/system/mcp-web"]);
  assert.deepEqual([posted[0].mcp.agents, posted[0].mcp.now, posted[0].mcp.inUse], [agents, 1234, 0]);
  const closed = fakePanel({ "GET /api/system/network": { blocked: false, mcp_enabled: true, mcp: { recent: false } } });
  await webSwitches(closed.panel, {});
  assert.deepEqual(closed.calls.map((c) => c[1]), ["/api/system/network"]);        // closed and idle: no list request
  assert.equal(closed.posted[0].mcp.agents, undefined);
});

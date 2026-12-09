/**
 * The WEB and Agents-W buttons of the panel's box (the owner, 2026-12-09: "li voglio anche nella barra della chat del
 * Plugin"), as the browser's (interface/js/components/web_activity.js):
 *   WEB       green while CarlEgid uses the Internet, red when this user blocked it (a click blocks / unblocks:
 *             PUT /api/system/network-block); whoever is not the owner sees only the block (GET /api/system/network
 *             answers 403), an engine without the routes: no button
 *   Agents-W  the MCP servers of the Internet: grey while allowed, green while in use, red when off (a click switches
 *             it: PUT /api/system/mcp-web); only for the owner
 * The webview asks for the state ({type: "webSwitches"}) while it is visible, or switches one ({action: "block" |
 * "mcp", value}); the answer is {type: "webState", web: {shown, on, blocked, what}, mcp: {shown, enabled, lit, what}}.
 */

"use strict";

const NETWORK = "/api/system/network", BLOCK = "/api/system/network-block", MCP = "/api/system/mcp-web";

/** The state of both buttons from the engine's answers (view: GET /api/system/network, null when refused). */
function webState(view, block) {
  const blocked = Boolean((block || view || {}).blocked);
  if (!view) return { web: { shown: Boolean(block), on: false, blocked, what: [] }, mcp: { shown: false } };
  const enabled = view.mcp_enabled !== false;
  const mcp = view.mcp || {};
  return {
    web: { shown: true, on: !blocked && Boolean(view.recent ?? view.active), blocked, what: view.what || [] },
    mcp: { shown: true, enabled, lit: enabled && Boolean(mcp.recent ?? mcp.active), what: mcp.what || [] },
  };
}

async function webSwitches(panel, message) {
  const client = panel.app.client;
  let warning = "";
  try {
    const value = Boolean(message.value);
    if (message.action === "block") await client.request(BLOCK, { method: "PUT", body: { blocked: value } });
    if (message.action === "mcp") await client.request(MCP, { method: "PUT", body: { enabled: value } });
  } catch (error) {
    warning = String(error.message || error);              // the state read below shows what the engine kept
  }
  const view = await client.request(NETWORK).catch(() => null);
  let block = null;
  if (!view || typeof view.blocked !== "boolean") block = await client.request(BLOCK).catch(() => null);
  panel.post({ type: "webState", ...webState(view, block), ...(warning ? { text: warning, level: "warning" } : {}) });
}

module.exports = { webState, webSwitches };

/**
 * WEB status bar item (the owner, 2026-10-23; the web interface's top bar has the same, interface/js/components/
 * web_activity.js): "$(globe) WEB", grey, green while CarlEgid uses the Internet (a web tool runs or a request to a
 * host outside this computer and the home network is open: engine/core/platform/net_activity.py); the tooltip says
 * what; red while this user has blocked his Internet with the WEB button (engine/core/platform/net_block.py), and a
 * click on it presses the button (PUT /api/system/network-block; a user who is not the owner sees only that state);
 * next to it "$(plug) MCP-W" (engine/integrations/mcp_web.py): green while enabled, grey when off, a filled dot
 * while CarlEgid uses an MCP server of the Internet. GET /api/system/network every POLL_MS while the window has the focus; an engine that does not answer (stopped,
 * older, not the owner) hides the item and is asked again every RETRY_MS.
 */

"use strict";

const vscode = require("vscode");

const POLL_MS = 1000;
const RETRY_MS = 10000;

/** A timer that never keeps the extension host (or a test run) alive by itself. */
function later(run, delay) {
  const timer = setTimeout(run, delay);
  if (timer && typeof timer.unref === "function") timer.unref();
  return timer;
}

/** {on, tooltip} of a snapshot from the engine. */
function webParts(view, t) {
  const on = Boolean(view && (view.recent ?? view.active));
  const what = ((view && view.what) || []).join(", ");
  const tooltip = on ? (what ? t("CarlEgid is using the Internet: {what}", { what }) : t("CarlEgid is using the Internet"))
    : t("CarlEgid is not using the Internet");
  return { on, tooltip };
}

/** {enabled, lit, text, tooltip} of the MCP-W item, its dot before the name as in the browser (the owner, 2026-11-16).
 *  Absent fields of an older engine: enabled, not lit. */
function mcpParts(view, t) {
  const enabled = !view || view.mcp_enabled !== false;
  const lit = enabled && Boolean(view && view.mcp && (view.mcp.recent ?? view.mcp.active));
  const what = ((view && view.mcp && view.mcp.what) || []).join(", ");
  const tooltip = !enabled ? t("MCP-W is off: CarlEgid uses no MCP server of the Internet (switch it in the web interface)")
    : lit ? t("CarlEgid is using MCP servers of the Internet: {what}", { what: what || "MCP" })
      : t("MCP-W is on: CarlEgid may use MCP servers of the Internet (switch it in the web interface)");
  return { enabled, lit, text: `$(plug) ${lit ? "$(circle-filled)" : "$(circle-outline)"} MCP-W`, tooltip };
}

/** The tooltip of a blocked user's WEB item (null: not blocked). */
function blockTooltip(view, t) {
  return view && view.blocked
    ? t("Internet blocked for you: CarlEgid does not go online for your chats, tools and persons (click to unblock)")
    : null;
}

class WebActivity {
  constructor(app) {
    this.app = app;
    this.item = vscode.window.createStatusBarItem("carlegid.web", vscode.StatusBarAlignment.Right, 101);
    this.item.name = "CarlEgid WEB";
    this.item.text = "$(globe) WEB";
    this.blocked = false;
    this.owner = true;                          // until /api/system/network answers 403: then only the button's state
    this.toggle = vscode.commands.registerCommand("carlegid.toggleWebBlock", () => this.toggleBlock());
    this.item.command = "carlegid.toggleWebBlock";
    this.mcp = vscode.window.createStatusBarItem("carlegid.mcpWeb", vscode.StatusBarAlignment.Right, 100.5);
    this.mcp.name = "CarlEgid MCP-W";
    this.timer = null;
    this.disposed = false;
    this.focus = vscode.window.onDidChangeWindowState(() => this.schedule(0));
    this.schedule(0);
  }

  schedule(delay) {
    clearTimeout(this.timer);
    if (!this.disposed && vscode.window.state.focused) this.timer = later(() => this.refresh(), delay);
  }

  async toggleBlock() {
    try {
      const view = await this.app.client.request("/api/system/network-block", { method: "PUT", body: { blocked: !this.blocked } });
      this.showBlock(view, null);
    } catch (_) { /* the next poll shows the state the engine keeps */ }
  }

  /** The item for a view: red while blocked, else green while online (on: null = only the button's state). */
  showBlock(view, on) {
    const t = this.app.t;
    const blocked = blockTooltip(view, t);
    this.blocked = Boolean(blocked);
    this.item.backgroundColor = this.blocked ? new vscode.ThemeColor("statusBarItem.errorBackground") : undefined;
    this.item.color = this.blocked ? undefined
      : on ? new vscode.ThemeColor("charts.green") : new vscode.ThemeColor("disabledForeground");
    this.item.tooltip = blocked || `${on === null ? t("CarlEgid may use the Internet for you")
      : webParts(view, t).tooltip} ${t("(click to block the Internet for you)")}`;
    this.item.show();
  }

  async refresh() {
    let view;
    if (this.owner) {
      try {
        view = await this.app.client.request("/api/system/network");
      } catch (_) {
        this.owner = false;                     // not the owner (403), or an older engine
        this.mcp.hide();
      }
    }
    if (!view) {
      try {
        this.showBlock(await this.app.client.request("/api/system/network-block"), null);
        this.schedule(POLL_MS);
      } catch (_) {
        this.item.hide();
        this.owner = true;                      // asked again from the start: the engine may be back
        clearTimeout(this.timer);
        if (!this.disposed) this.timer = later(() => this.schedule(0), RETRY_MS);
      }
      return;
    }
    this.showBlock(view, webParts(view, this.app.t).on);
    const mcp = mcpParts(view, this.app.t);
    this.mcp.text = mcp.text;
    this.mcp.tooltip = mcp.tooltip;
    this.mcp.color = mcp.enabled ? new vscode.ThemeColor("charts.green") : new vscode.ThemeColor("disabledForeground");
    this.mcp.show();
    this.schedule(POLL_MS);
  }

  dispose() {
    this.disposed = true;
    clearTimeout(this.timer);
    this.focus.dispose();
    this.toggle.dispose();
    this.item.dispose();
    this.mcp.dispose();
  }
}

module.exports = { WebActivity, webParts, mcpParts, blockTooltip };

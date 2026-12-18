/**
 * The WEB and Agents-W chips, in the chat box's row since 2026-12-09 (the top bar without a box; the owner, 2026-10-23
 * and 2026-10-24; MCP-W renamed Agents-W 2026-11-26).
 *   WEB    grey, green while CarlEgid uses the Internet (a web tool runs or a request to a host outside this computer
 *          and the home network is open: engine/core/platform/net_activity.py); the tooltip says what. A BUTTON
 *          (the owner, 2026-11-08): pressed it turns red and blocks the Internet for this user's own CarlEgid (his
 *          chats, tools and automations; never the others'), until pressed again, also after a restart
 *          (PUT /api/system/network-block, engine/core/platform/net_block.py). Every signed-in user has it: whoever
 *          is not the owner sees only his button's state (GET /api/system/network-block), not CarlEgid's activity.
 *   Agents-W  the MCP servers of the Internet (engine/integrations/mcp_web.py; #mcp-web, the internal name stays):
 *          grey while enabled (the default), green while in use, red when off, a click switches it; the light next to
 *          it is lit while CarlEgid uses one (Parallel Search for web_search, the official registry, a remote
 *          connector). Its count opens the list of those web agents (web_agents.js), like Agents-L's.
 * With the controls grouped in the Modes menu (8e, the default) Agents-W is there and the WEB light is also lit by its use.
 * The alert (net_attempts_alert.js): an attempt to go online the red button stopped opens it at once, with the address
 * and the data; a number on the button counts those not seen yet.
 * One GET /api/system/network every POLL_MS feeds both, while the tab is visible, nothing while it is hidden; both
 * are hidden for whoever is not the owner (the route answers 403) or with an engine that does not have the route.
 */

import { t } from "../i18n/index.js";
import { NetAttemptsAlert } from "./net_attempts_alert.js";
import { WebAgents } from "./web_agents.js";

const POLL_MS = 1000;

/** {on, title} of the WEB chip for a snapshot from the engine. */
export function webParts(view) {
  const on = Boolean(view?.recent ?? view?.active);
  const what = (view?.what || []).join(", ");
  return {
    on,
    title: on ? (what ? t("CarlEgid is using the Internet: {what}", { what }) : t("CarlEgid is using the Internet"))
      : t("CarlEgid is not using the Internet"),
  };
}

/** {blocked, title} of the WEB button when this user blocked the Internet (null: not blocked). */
export function blockParts(view) {
  if (!view?.blocked) return null;
  return { blocked: true, title: t("Internet blocked for you: CarlEgid does not go online for your chats and tools (click to unblock)") };
}

/** {enabled, lit, title} of the Agents-W chip (absent fields of an older engine: enabled, not lit). */
export function mcpParts(view) {
  const enabled = view?.mcp_enabled !== false;
  const lit = enabled && Boolean(view?.mcp?.recent ?? view?.mcp?.active);
  const what = (view?.mcp?.what || []).join(", ");
  const title = !enabled ? t("Agents-W off: no MCP server of the Internet (click to turn on)")
    : lit ? t("CarlEgid is using MCP servers of the Internet: {what}", { what: what || "MCP" })
      : t("Agents-W on: CarlEgid may use MCP servers of the Internet (click to turn off)");
  return { enabled, lit, title };
}

export class WebActivity {
  constructor(client, element, mcpElement = null) {
    this.client = client;
    this.element = element;
    this.mcp = mcpElement;
    this.timer = null;
    if (!element) return;
    // The dot before the name, like Agents-W and Agents-L (the owner, 2026-11-16)
    element.replaceChildren(Object.assign(document.createElement("span"), { className: "web-activity-led" }),
      document.createTextNode("WEB"));
    this.blocked = false;
    this.owner = true;                       // until /api/system/network answers 403: then only the button's state
    element.addEventListener("click", () => this.toggleBlock());
    this.alert = new NetAttemptsAlert(client, element);   // what the red button stopped, shown at once (2026-12-18)
    if (this.mcp) {
      this.mcp.replaceChildren(Object.assign(document.createElement("span"), { className: "web-activity-led" }),
        document.createTextNode(t("Agents-W")));                          // the dot before the name (the owner, 2026-11-16)
      this.mcp.addEventListener("click", () => this.toggleMcp());
      this.agents = new WebAgents(client, this.mcp);                       // the count and the list of the web agents
    }
    // In the chat box's row, beside Agents-L (the owner, 2026-12-09: "non li voglio fuori dalla barra della chat");
    // the top bar when there is no box
    const row = document.querySelector?.(".composer .composer-row");
    if (row) {
      const before = row.querySelector(".agents-badge:not(.web-agents)") || row.querySelector(".spacer");
      row.insertBefore(element, before);
      if (this.mcp) row.insertBefore(this.mcp.closest?.(".web-agents") || this.mcp, before);
    }
    document.addEventListener("visibilitychange", () => this.schedule(0));
    this.schedule(0);
  }

  schedule(delay) {
    clearTimeout(this.timer);
    if (document.visibilityState === "visible") this.timer = setTimeout(() => this.refresh(), delay);
  }

  async toggleMcp() {
    const enabled = !this.mcp.classList.contains("enabled");
    try {
      this.render(await this.client.request("/api/system/mcp-web", { method: "PUT", body: { enabled } }));
    } catch (_) { /* the next poll shows the state the engine keeps */ }
  }

  async toggleBlock() {
    try {
      const view = await this.client.request("/api/system/network-block", { method: "PUT", body: { blocked: !this.blocked } });
      this.renderBlock(view);
    } catch (_) { /* the next poll shows the state the engine keeps */ }
  }

  /** The button's red state, over whatever the activity view says. True when it is red. */
  renderBlock(view) {
    const block = blockParts(view);
    this.blocked = Boolean(block);
    this.element.hidden = false;
    this.element.classList.toggle("blocked", this.blocked);
    // no aria-pressed (UI audit 27/11): "pressed" meant blocked; the name says the state and the click in words
    this.element.removeAttribute("aria-pressed");
    if (!block) return false;
    this.element.classList.remove("on");
    this.element.title = block.title;
    this.element.setAttribute("aria-label", block.title);
    return true;
  }

  render(view) {
    let { on, title } = webParts(view);
    title = `${title} ${t("(click to block the Internet for you)")}`;
    const mcpUse = this.mcp && document.body.classList.contains("compact-controls") && mcpParts(view).lit;
    if (mcpUse && !on) {                 // 8e: Agents-W sits in the Modes menu, its light joins the WEB light
      on = true;
      title = mcpParts(view).title;
    }
    this.element.hidden = false;
    if (!this.renderBlock(view)) {
      this.element.classList.toggle("on", on);
      this.element.title = title;
      this.element.setAttribute("aria-label", title);
    }
    if (!this.mcp) return;
    const mcp = mcpParts(view);
    this.mcp.hidden = false;
    this.mcp.classList.toggle("enabled", mcp.enabled);
    this.mcp.classList.toggle("lit", mcp.lit);
    this.mcp.title = mcp.title;
    this.mcp.setAttribute("aria-label", mcp.title);
    this.mcp.setAttribute("aria-pressed", String(mcp.enabled));
    this.agents.paint(mcp);
  }

  async refresh() {
    let view;
    if (this.owner) {
      try {
        view = await this.client.request("/api/system/network");
      } catch (_) {
        this.owner = false;                  // not the owner (403), or an older engine: only the button's state
        if (this.mcp) {
          this.mcp.hidden = true;
          this.agents.hide();
        }
      }
    }
    if (view) {
      this.render(view);
      this.alert.check(view.attempts);
    } else {
      try {
        view = await this.client.request("/api/system/network-block");
      } catch (_) {
        this.element.hidden = true;          // an engine without the button: no chip, no more requests
        return;
      }
      this.alert.check(view.attempts);
      if (!this.renderBlock(view)) {
        const title = `${t("CarlEgid may use the Internet for you")} ${t("(click to block the Internet for you)")}`;
        this.element.title = title;
        this.element.setAttribute("aria-label", title);
      }
    }
    this.schedule(POLL_MS);
  }
}

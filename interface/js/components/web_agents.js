/**
 * Agents-W (the owner, 2026-11-26: "deve comportarsi come il bottone agenti dentro la chat"): the MCP-W chip of the
 * top bar as a pill like Agents-L (agents_badge.js), its CSS reused:
 *   body   the MCP-W switch itself (#mcp-web, web_activity.js): grey enabled, green in use, red off; a click switches it
 *   count  the web agents IN USE now (the owner, 2026-12-10: "il numero in base agli agenti in uso, se non ci sono
 *          agenti non dovrebbero comparire numeri"), as Agents-L counts its running sub-agents: no number while none
 *          works, only the caret ▾; a click opens / closes the list of every configured web agent (the MCP servers
 *          of the Internet: Parallel Search, the official registry, every remote connector) with name, how it is
 *          reached, what it is doing now, when it was last used, its state (GET /api/system/mcp-web,
 *          engine/integrations/mcp_web_servers.py). No hover popup: only a short native title.
 * The list is asked again at every paint (web_activity.js paints once a second while the tab is visible) while it is
 * open or an agent works, else every LIST_MS; an engine without the route: no count, the switch as before.
 */

import { el } from "../utils/dom.js";
import { mark, t } from "../i18n/index.js";
import { formatDuration } from "./activity_line.js";

const ROUTE = "/api/system/mcp-web";
const LIST_MS = 60000;

export const ROLE_TEXTS = { search: mark("web search"), registry: mark("finds MCP servers"), connector: mark("connector") };
export const STATE_TEXTS = { off: mark("off"), idle: mark("idle"), in_use: mark("in use now") };

/** "1 web agent" / "3 web agents" (translated). */
export function webAgentsCountText(count) {
  return count === 1 ? t("1 web agent") : t("{count} web agents", { count });
}

/** When an agent was last used, against the engine clock ("never" before its first use since the start). */
export function lastUsedText(lastAt, now) {
  if (typeof lastAt !== "number") return t("never used");
  return t("used {time} ago", { time: formatDuration(Math.max(0, now - lastAt)) });
}

export class WebAgents {
  /** client: the engine; button: the MCP-W switch (#mcp-web), wrapped here with the count and the list. */
  constructor(client, button) {
    this.client = client;
    this.button = button;
    this.agents = [];
    this.now = 0;
    this.loadedAt = 0;
    this.loading = null;
    this.expanded = false;
    this.label = el("span.agents-badge-text");
    this.count = el("button.agents-badge-count.settled", { type: "button", "aria-expanded": "false",
      onclick: (event) => { event.stopPropagation?.(); this.setExpanded(!this.expanded); } },
    [this.label, el("span.agents-badge-caret", { "aria-hidden": "true", text: "▾" })]);
    this.count.hidden = true;
    this.list = el("ul.agents-badge-list.web-agents-list");
    this.list.hidden = true;
    this.list.addEventListener("click", (event) => event.stopPropagation?.());
    this.root = el("span.agents-badge.web-agents.enabled.idle");
    this.root.hidden = button.hidden;
    if (button.parentNode) button.before(this.root);
    this.root.append(button, this.count, this.list);
    document.addEventListener?.("click", () => this.setExpanded(false));
    document.addEventListener?.("keydown", (event) => { if (event.key === "Escape") this.setExpanded(false); });
  }

  /** The state of the MCP-W switch ({enabled, lit} of web_activity.js mcpParts) on the pill; the list when due. */
  paint({ enabled, lit }) {
    this.root.hidden = false;
    this.root.classList.toggle("enabled", enabled);
    this.root.classList.toggle("blocked", !enabled);
    this.root.classList.toggle("lit", lit);
    this.root.classList.toggle("idle", !lit);
    if (this.expanded || lit || this.inUse() > 0 || Date.now() - this.loadedAt > LIST_MS) this.load();
  }

  hide() {
    this.setExpanded(false);
    this.root.hidden = true;
  }

  /** One request at a time; a failure (an older engine) hides the count and keeps the switch. */
  load() {
    if (this.loading || !this.client) return this.loading;
    this.loadedAt = Date.now();
    this.loading = this.client.request(ROUTE)
      .then((view) => this.show(view))
      .catch(() => { this.agents = []; this.showCount(); this.setExpanded(false); })
      .finally(() => { this.loading = null; });
    return this.loading;
  }

  show(view) {
    this.agents = Array.isArray(view?.agents) ? view.agents.filter((agent) => agent && agent.id) : [];
    this.now = typeof view?.now === "number" ? view.now : Date.now() / 1000;
    this.showCount();
    if (this.expanded) this.render();
  }

  /** The web agents working now (state in_use). */
  inUse() {
    return this.agents.filter((agent) => agent.state === "in_use").length;
  }

  showCount() {
    const total = this.agents.length;
    const busy = this.inUse();
    this.label.textContent = busy > 0 ? String(busy) : "";          // no number while no web agent works
    this.label.hidden = busy === 0;
    this.count.hidden = total === 0;
    this.count.classList.toggle("settled", busy === 0);
    const what = this.expanded ? t("Hide the web agents") : t("Show the web agents");
    this.count.title = what;
    this.count.setAttribute("aria-label", `${webAgentsCountText(total)}: ${what}`);
  }

  setExpanded(expanded) {
    const open = Boolean(expanded) && this.agents.length > 0;
    if (open === this.expanded && this.list.hidden === !open) return;
    this.expanded = open;
    this.list.hidden = !open;
    this.count.setAttribute("aria-expanded", String(open));
    this.root.classList.toggle("expanded", open);
    this.showCount();
    if (open) {
      this.render();
      this.load();
    }
  }

  render() {
    this.list.replaceChildren(el("li.web-agents-head", { text: t("Web agents: the MCP servers of the Internet") }),
      ...this.agents.map((agent) => this.row(agent)));
  }

  row(agent) {
    const role = ROLE_TEXTS[agent.role] ? t(ROLE_TEXTS[agent.role]) : (agent.role || "");
    const state = STATE_TEXTS[agent.state] ? t(STATE_TEXTS[agent.state]) : (agent.state || "");
    const doing = (agent.doing || []).join(", ");
    return el("li.agents-badge-item.web-agents-item", { "data-agent-id": agent.id, "data-state": agent.state || "" }, [
      el("span.agents-badge-name", { text: role ? `${agent.name} · ${role}` : agent.name }),
      el("span.agents-badge-task", { text: agent.reach || "", title: agent.reach || "" }),
      el("span.agents-badge-elapsed", { text: lastUsedText(agent.last_at, this.now) }),
      el("span.agents-badge-state", { text: state }),
      agent.state === "in_use" ? el("span.web-agents-doing", {
        text: doing ? t("Now: {what}", { what: doing }) : t("Now: talking to the server") }) : null,
    ]);
  }
}

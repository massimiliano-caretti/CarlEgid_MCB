/**
 * The Agents-L control next to the model selector (the owner, 2026-11-16; "Agenti-L", the local agents, 2026-11-26): a
 * bordered pill like WEB / Agents-W, always shown.
 *   grey    agents allowed, none running
 *   green   sub-agents of the turn running (a blinking light); the count with its caret opens the list of them
 *   red     pressed: the agents are blocked for this user's turns (PUT /api/system/agents-block,
 *           engine/core/platform/agents_block.py): no delegation, explorer, arena or team starts; the agents already
 *           running are not stopped (their count stays and opens the list). Kept by the engine per user, after a
 *           restart too, like the WEB button; pressed again it unblocks.
 * The pill body (light + "Agents-L") toggles the block (aria-pressed); the count opens the agents map of the chat
 * (agents_map.js, AGM-1, loaded on its first opening: every agent of the chat, finished ones too until dismissed); the
 * caret ▾, always shown as Agents-W's (the owner, 2026-12-10), toggles the list (aria-expanded): the agents running,
 * or with none at work the agents ready to use (the built-in specialists CarlEgid starts by itself, the custom agents
 * of the Library, the domain agents: GET /api/agents, read by main.js into appState) and a button to the Library.
 * Three separate buttons, never ambiguous; a click elsewhere or Escape closes the list. The list ends with "Agents
 * board" (agents_map_board.js, PC-3.5, loaded on its first opening: every running session of the person's chats as a
 * card, open / stop / approve), which the #/board address opens too. With no agent running, the
 * count stays (grey) while the chat's map keeps finished agents ("kept" of the events, or GET /api/chat/{id}/agents
 * when another chat opens).
 *
 * Fed by the "agents" events of the engine (engine/agents/runs/agent_runs.py): each one carries the whole current
 * list {id, name, kind, task, started_at, state} and the engine time "now" (the elapsed times are computed
 * against it, so a browser clock that differs from the engine one does not matter). The list shows name and kind,
 * task, elapsed time and state; the elapsed times tick once a second while agents run; clear() (end of the turn,
 * chat switched) empties it.
 */

import { el } from "../utils/dom.js";
import { mark, t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { formatDuration } from "./activity_line.js";

const TICK_MS = 1000;
const BLOCK_ROUTE = "/api/system/agents-block";
const BOARD_HASH = "#/board";

export const STATE_TEXTS = {
  queued: mark("queued"),
  starting: mark("starting"),
  running: mark("running"),
  scoring: mark("scoring"),
};

// What the built-in specialists do (engine/agents/specialists/*.md; another name is shown as it is)
export const BUILT_IN_TEXTS = {
  coder: mark("writes, runs, tests and fixes code"),
  researcher: mark("Internet research with its sources"),
  documents: mark("documents: PDF, Word, presentations, spreadsheets"),
  media: mark("images, video and audio"),
  computer: mark("operates the desktop, programs and files"),
  email: mark("reads and writes emails"),
};

export const KIND_TEXTS = {
  specialist: mark("specialist"),
  custom: mark("custom agent"),
  explorer: mark("explorer"),
  isolated: mark("isolated copy"),
  arena: mark("Arena attempt"),
  best_of_n: mark("best-of-N attempt"),
  tree_search: mark("tree search node"),
  team: mark("team member"),
  reviewer: mark("reviewer"),
};

/** "1 agent" / "3 agents" (translated): the count's accessible name. */
export function agentsCountText(count) {
  return count === 1 ? t("1 agent") : t("{count} agents", { count });
}

/** The pill's title for a state (blocked wins: running agents started before the block keep their count). */
export function switchTitle(blocked, count) {
  if (blocked) return t("Agents blocked for you: CarlEgid starts no sub-agent for your chats (click to unblock)");
  if (count > 0) {
    return t("{agents} running: CarlEgid is using agents (click to block new agents)", { agents: agentsCountText(count) });
  }
  return t("Agents allowed: CarlEgid may start sub-agents for your chats (click to block them)");
}

export class AgentsBadge {
  /**
   * root: the empty container next to the model selector; client: the engine (the block, the map); now: clock in ms
   * (tests); controller: the chat (the map sends a message through it, reads its context); openMap: (tests).
   */
  constructor(root, { client = null, now = () => Date.now(), controller = null, openMap = null,
    openBoard = null } = {}) {
    this.root = root;
    // In the chat box's row, as in Claude (the owner, 2026-11-16), before the spacer; the top bar when there is no box
    const row = typeof document !== "undefined" ? document.querySelector?.(".composer .composer-row") : null;
    if (row && root && root.parentNode !== row) row.insertBefore(root, row.querySelector(".spacer"));
    this.client = client;
    this.now = now;
    this.agents = [];
    this.offset = 0;              // browser seconds - engine seconds, from the last event
    this.expanded = false;
    this.blocked = false;
    this.timer = null;
    this.controller = controller;
    this.openMap = openMap || ((options) => import("./agents_map.js").then((m) => m.openAgentsMap(this.client, options)));
    this.openBoard = openBoard
      || ((options) => import("./agents_map_board.js").then((m) => m.openAgentsBoard(this.client, options)));
    this.chat = "";
    this.kept = 0;                // the chat's agents on its map, finished ones included
    this.dot = el("span.agents-badge-dot", { "aria-hidden": "true" });
    this.switch = el("button.agents-switch", { type: "button", "aria-pressed": "false", onclick: () => this.toggleBlock() },
      [this.dot, el("span.agents-switch-text", { text: t("Agents-L") })]);
    this.label = el("span.agents-badge-text");
    this.mapButton = el("button.agents-badge-count", { type: "button", onclick: () => this.showMap() }, [this.label]);
    this.toggle = el("button.agents-badge-toggle", { type: "button", "aria-expanded": "false",
      onclick: (event) => { event?.stopPropagation?.(); this.setExpanded(!this.expanded); } },
    [el("span.agents-badge-caret", { "aria-hidden": "true", text: "▾" })]);
    this.list = el("ul.agents-badge-list");
    this.list.hidden = true;
    this.list.addEventListener?.("click", (event) => event.stopPropagation?.());
    if (typeof document !== "undefined") {          // a click elsewhere or Escape closes the list
      document.addEventListener?.("click", () => { if (this.expanded) this.setExpanded(false); });
      document.addEventListener?.("keydown", (event) => { if (event.key === "Escape" && this.expanded) this.setExpanded(false); });
    }
    root.classList.add("agents-pill");
    root.replaceChildren(this.switch, this.mapButton, this.toggle, this.list);
    this.clear();                 // grey, no count, until a sub-agent starts
    this.ready = this.loadBlock();
    appState.on?.("currentConversationId", (id) => this.setChat(id));
    if (typeof window !== "undefined") {             // the #/board address opens the agents board
      const fromAddress = () => {
        if (typeof location !== "undefined" && location.hash === BOARD_HASH) this.showBoard();
      };
      window.addEventListener?.("hashchange", fromAddress);
      this.ready.then(fromAddress);
    }
  }

  /** The agents board: every running session of this person, one card each (its module loads now, the first time). */
  showBoard() {
    this.setExpanded(false);
    return this.openBoard({ controller: this.controller });
  }

  /** The list's last row: the way to the agents board. */
  boardRow() {
    const what = t("Every agent session running now, one card each: open, stop or approve");
    return el("li.agents-badge-actions", {}, [el("button.agents-badge-library.agents-badge-board", { type: "button",
      text: t("Agents board"), title: what, onclick: () => this.showBoard() })]);
  }

  /** Another chat on screen: its map's count (a chat whose map is empty costs the engine nothing). */
  setChat(id) {
    const chat = String(id || "");
    if (chat === this.chat) return;
    this.chat = chat;
    this.setKept(0);
    if (!chat || !this.client) return;
    this.client.request(`/api/chat/${encodeURIComponent(chat)}/agents`)
      .then((map) => { if (this.chat === chat) this.setKept(Array.isArray(map?.agents) ? map.agents.length : 0); })
      .catch(() => { /* an older engine: no map */ });
  }

  setKept(count) {
    this.kept = Math.max(0, Number(count) || 0);
    this.showCount();
  }

  /** The count: the agents running (green), else the finished ones kept on the map (grey), else nothing. */
  showCount() {
    const running = this.agents.length;
    const total = running || this.kept;
    this.label.textContent = String(total);
    this.mapButton.hidden = total === 0;
    this.mapButton.classList[running === 0 ? "add" : "remove"]("settled");
    const name = `${agentsCountText(total)}: ${t("Open the agents map")}`;
    this.mapButton.title = name;
    this.mapButton.setAttribute("aria-label", name);
  }

  /** The agents map of the chat on screen (its module, style and texts load now, the first time). */
  showMap() {
    const chat = this.chat || appState.get?.("currentConversationId") || "";
    const controller = this.controller;
    return this.openMap({
      chat,
      context: () => controller?.lastContextUsage || null,
      send: (text) => controller?.send({ text }),
      onCount: (count) => { if (this.chat === chat || !this.chat) this.setKept(count); },
    });
  }

  get count() {
    return this.agents.length;
  }

  /** The state the engine keeps for this user (an engine without the route: allowed). */
  async loadBlock() {
    if (!this.client) return;
    try {
      this.setBlocked((await this.client.request(BLOCK_ROUTE))?.blocked);
    } catch (_) { /* an older engine: allowed */ }
  }

  async toggleBlock() {
    const wanted = !this.blocked;
    if (!this.client) {
      this.setBlocked(wanted);
      return;
    }
    try {
      this.setBlocked((await this.client.request(BLOCK_ROUTE, { method: "PUT", body: { blocked: wanted } }))?.blocked);
    } catch (_) { /* unchanged: the engine keeps the state */ }
  }

  setBlocked(blocked) {
    this.blocked = Boolean(blocked);
    this.paint();
    if (this.expanded && !this.agents.length) this.renderAvailable();
  }

  /** The pill's colour and texts: red blocked, green running, grey idle. */
  paint() {
    const running = this.agents.length > 0;
    this.root.classList.toggle("blocked", this.blocked);
    this.root.classList.toggle("enabled", !this.blocked);
    this.root.classList.toggle("lit", running && !this.blocked);
    this.root.classList.toggle("idle", !running);
    this.switch.setAttribute("aria-pressed", String(this.blocked));
    const title = switchTitle(this.blocked, this.agents.length);
    this.switch.title = title;
    this.switch.setAttribute("aria-label", `${t("Agents-L")}: ${title}`);
  }

  /** An "agents" event: the whole current list. */
  update(event) {
    const agents = Array.isArray(event?.agents) ? event.agents : [];
    if (typeof event?.now === "number") this.offset = this.now() / 1000 - event.now;
    this.agents = agents.filter((agent) => agent && agent.id);
    if (typeof event?.kept === "number") this.kept = event.kept;
    if (!this.agents.length) {
      this.clear();
      return;
    }
    this.render();
    this.startTicking();
  }

  /** End of the turn (or another chat on screen): no agent, a still light (grey, or red when blocked). */
  clear() {
    this.agents = [];
    this.stopTicking();
    this.setExpanded(false);
    this.list.replaceChildren();
    this.showCount();
    this.root.hidden = false;
    this.paint();
  }

  setExpanded(expanded) {
    this.expanded = Boolean(expanded);
    this.list.hidden = !this.expanded;
    this.toggle.setAttribute("aria-expanded", String(this.expanded));
    const running = this.agents.length;
    const what = running ? (this.expanded ? t("Hide the running agents") : t("Show the running agents"))
      : (this.expanded ? t("Hide the available agents") : t("Show the available agents"));
    this.toggle.title = what;
    this.toggle.setAttribute("aria-label", running ? `${agentsCountText(running)}: ${what}` : what);
    this.root.classList.toggle("expanded", this.expanded);
    if (this.expanded && !running) this.renderAvailable();
  }

  /**
   * No agent at work: the agents ready to use and the way to the Library. Drawn at once from what main.js last read
   * (appState), then read again from GET /api/agents (a page with no chat open has not read them yet).
   */
  renderAvailable(fresh = false) {
    if (!fresh && this.client?.agents) {
      const chat = this.chat || appState.get?.("currentConversationId") || "";
      this.client.agents(chat || undefined).then((data) => {
        appState.set?.({ agents: data.agents || [], domainAgents: data.domain_agents || [],
          builtInAgents: data.built_in || [], roleAgents: data.roles || [] });
        if (this.expanded && !this.agents.length) this.renderAvailable(true);
      }).catch(() => { /* an older engine or a refused read: what is known stays */ });
    }
    const builtIn = appState.get?.("builtInAgents") || [];
    const custom = appState.get?.("agents") || [];
    const domain = appState.get?.("domainAgents") || [];
    const rows = [
      ...builtIn.map((name) => this.readyRow(name, t("built-in agent"), BUILT_IN_TEXTS[name] ? t(BUILT_IN_TEXTS[name]) : "")),
      ...custom.map((agent) => this.readyRow(agent.name, t("custom agent"), agent.description || "")),
      ...domain.map((agent) => this.readyRow(agent.label || agent.name, t("built-in agent"), agent.description || "")),
    ];
    const head = this.blocked ? t("Agents blocked: CarlEgid starts none until you unblock them.")
      : t("No agent at work now. Ready to use:");
    const library = el("button.agents-badge-library", { type: "button", text: t("Create or manage agents"),
      onclick: () => {
        this.setExpanded(false);
        document.dispatchEvent(new CustomEvent("carlegid:open-library", { detail: { tab: "agents" } }));
      } });
    this.list.replaceChildren(el("li.web-agents-head", { text: head }), ...rows,
      el("li.agents-badge-actions", {}, [library]), this.boardRow());
  }

  readyRow(name, kind, what) {
    return el("li.agents-badge-item.agents-badge-ready", { "data-agent": name, "data-state": "ready" }, [
      el("span.agents-badge-name", { text: kind ? `${name} · ${kind}` : name }),
      el("span.agents-badge-task", { text: what, title: what }),
    ]);
  }

  elapsedSeconds(agent) {
    return Math.max(0, this.now() / 1000 - this.offset - Number(agent.started_at || 0));
  }

  render() {
    this.root.hidden = false;
    this.showCount();
    this.setExpanded(this.expanded);
    this.list.replaceChildren(...this.agents.map((agent) => this.row(agent)), this.boardRow());
    this.paint();
  }

  row(agent) {
    const kind = KIND_TEXTS[agent.kind] ? t(KIND_TEXTS[agent.kind]) : (agent.kind || "");
    const name = agent.name || kind;
    const state = STATE_TEXTS[agent.state] ? t(STATE_TEXTS[agent.state]) : (agent.state || "");
    return el("li.agents-badge-item", { "data-agent-id": agent.id, "data-state": agent.state || "" }, [
      el("span.agents-badge-name", { text: kind && kind !== name ? `${name} · ${kind}` : name }),
      el("span.agents-badge-task", { text: agent.task || "", title: agent.task || "" }),
      el("span.agents-badge-elapsed", { text: formatDuration(this.elapsedSeconds(agent)) }),
      el("span.agents-badge-state", { text: state }),
    ]);
  }

  /** Only the elapsed times change between two events. */
  tick() {
    const rows = this.list.querySelectorAll("li.agents-badge-item");
    rows.forEach((row, index) => {
      const agent = this.agents[index];
      const elapsed = row.querySelector("span.agents-badge-elapsed");
      if (agent && elapsed) elapsed.textContent = formatDuration(this.elapsedSeconds(agent));
    });
  }

  startTicking() {
    if (this.timer) return;
    this.timer = setInterval(() => this.tick(), TICK_MS);
  }

  stopTicking() {
    if (this.timer) clearInterval(this.timer);
    this.timer = null;
  }
}

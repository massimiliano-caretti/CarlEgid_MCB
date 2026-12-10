// @ts-check
/**
 * The agents board (PC-3.5): every agent session of this person running on this engine now, one card each, with
 * open / stop / approve from the board. Opened by "Agents board" in the Agents-L list (agents_badge.js), the "/board"
 * command and the #/board address; loaded on its first opening with the agents map's stylesheet, its own
 * (css/agents_board.css) and the map's catalog (i18n/pages/agents_map). The engine side is
 * engine/api/routes/chat/agent_sessions.py.
 *
 *   card      a status dot and the chat's title (needs your OK amber, working green, waiting for its turn a ring,
 *             stopping orange, finished grey: the agents map's colours); the step it is at in the chat's own words
 *             ("Step 4 · Running read_file… · dates.py"); time · tokens · context; the size of the turn's changes
 *             (+added −removed · files); its sub-agents (they open the chat's agents map); the batch item it is
 *   needs you the permission request waiting, its first line; "Approve…" opens THE CHAT'S OWN permission dialog
 *             (permission_dialog.js, every choice the chat offers, destructive and form requests included), whose
 *             answer goes to POST /api/permissions/{id} as from the chat: the board never decides by itself
 *   actions   Open (the chat), Stop (the chat's own stop: POST /api/chat/{id}/stop, or the chat's Stop button when
 *             it is the chat on screen)
 *   batches   the owner's `carlegid batch` runs: a bar of done / failed / working / queued items
 *   projects  the projects run by several agents (PC-7.1, agents_map_projects.js), above the sessions: their tasks
 *             in lanes, the shared budget, the evidence, the integrated patch waiting for the owner's decision
 *   live      one cheap GET /api/agent-sessions every POLL_MS, only while the board is open and the tab visible
 *             (no engine event stream spans every chat); the elapsed times tick locally once a second; a session
 *             that ended stays KEEP_ENDED_MS as finished, so its end is seen
 */

import { t, tEngine } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { appState } from "../state/app_state.js";
import { el } from "../utils/dom.js";
import { formatDuration } from "./activity_line.js";
import { openAgentsMap } from "./agents_map.js";
import {
  batchGroups, batchLine, countsOf, diffParts, elapsedOf, mergeSessions, ordered, permissionLine, statusOf, statusText,
  stepText, summaryText, tokensText,
} from "./agents_map_board_view.js";
import { openDialog } from "./dialog.js";
import { ProjectsPanel } from "./agents_map_projects.js";
import { PermissionDialog } from "./permission_dialog.js";
import { showToast } from "./toast.js";

export const POLL_MS = 3000;
export const BOARD_HASH = "#/board";
const TICK_MS = 1000;
const ROUTE = "/api/agent-sessions";
const STYLES = [["agents-map-style", "css/agents_map.css"], ["agents-board-style", "css/agents_board.css"]];

/** @type {AgentsBoard | null} */
let shown = null;

function loadStyles() {
  return Promise.all(STYLES.map(([id, href]) => (document.getElementById(id) ? null : new Promise((resolve) => {
    document.head.append(el("link", { id, rel: "stylesheet", href, onload: resolve, onerror: resolve }));
  }))));
}

/**
 * @typedef {{controller?: any, openChat?: (id: string) => any, permissions?: any, openMap?: typeof openAgentsMap,
 *   now?: () => number, pollMs?: number}} BoardOptions
 */

export class AgentsBoard {
  /** @param {any} client @param {BoardOptions} [options] */
  constructor(client, options = {}) {
    this.client = client;
    this.options = options;
    this.now = options.now || (() => Date.now());
    this.pollMs = options.pollMs || POLL_MS;
    this.sessions = /** @type {import("./agents_map_board_view.js").Session[]} */ ([]);
    this.batches = /** @type {any[]} */ ([]);
    this.stopping = new Set();
    this.asked = new Set();                 // permission requests whose dialog the board opened
    this.loaded = false;
    this.failed = false;
    this.loading = /** @type {Promise<any> | null} */ (null);
    this.poll = null;
    this.timer = null;
    this.dialog = /** @type {any} */ (null);
    // The chat's own dialog; its answer goes to the chat's route, then the board looks again at once
    this.permissions = options.permissions || new PermissionDialog({
      resolvePermission: (id, decision, content) => this.resolve(id, decision, content),
    });
    this.onVisibility = () => this.wake();
    // The projects run by several agents (PC-7.1), above the live sessions, read on the same looks
    this.projects = new ProjectsPanel(client, { onChange: () => this.render(), openChat: (id) => this.openChat(id) });
  }

  async open() {
    this.live = el("span.agb-live", { title: t("Updated every few seconds while the board is open") },
      [el("span.agb-live-dot", { "aria-hidden": "true" }), el("span", { text: t("Live") })]);
    this.dialog = openDialog(/** @type {any} */ ({ title: t("Agents board"), wide: true, headerExtra: this.live,
      onClose: () => this.closed() }));
    this.dialog.dialog.classList.add("agents-board-dialog");
    this.summary = el("p.agb-summary", { "aria-live": "polite" });
    this.body = el("div.agb-body");
    this.dialog.body.replaceChildren(this.summary, this.body);
    this.render();
    this.timer = setInterval(() => this.tick(), TICK_MS);
    document.addEventListener("visibilitychange", this.onVisibility);
    await this.refresh();
    return this;
  }

  closed() {
    if (this.poll) clearTimeout(this.poll);
    if (this.timer) clearInterval(this.timer);
    this.poll = this.timer = null;
    this.dialog = null;
    document.removeEventListener("visibilitychange", this.onVisibility);
    if (typeof location !== "undefined" && location.hash === BOARD_HASH) {
      history.replaceState?.(null, "", `${location.pathname}${location.search || ""}`);    // the address forgets it
    }
    if (shown === this) shown = null;
  }

  close() {
    this.dialog?.close();
  }

  // ---------------------------------------------------------------- live

  /** One request at a time; the next one POLL_MS after it, while the board is open and the tab visible. */
  refresh() {
    if (this.loading) return this.loading;
    if (this.poll) clearTimeout(this.poll);
    this.poll = null;
    this.loading = Promise.all([this.client.request(ROUTE)
      .then((data) => { this.failed = false; this.load(data); })
      .catch(() => { this.failed = true; }), this.projects.load().catch(() => null)])
      .finally(() => {
        this.loading = null;
        this.loaded = true;
        this.render();
        this.schedule();
      });
    return this.loading;
  }

  schedule() {
    const hidden = typeof document !== "undefined" && document.hidden;
    if (!this.dialog || hidden || this.poll) return;
    this.poll = setTimeout(() => { this.poll = null; this.refresh(); }, this.pollMs);
  }

  /** The tab visible again: a fresh look at once (hidden, the next request simply is not scheduled). */
  wake() {
    if (this.dialog && !(typeof document !== "undefined" && document.hidden)) this.refresh();
  }

  /** An answer of GET /api/agent-sessions. */
  load(data) {
    const fresh = Array.isArray(data?.sessions) ? data.sessions.filter((session) => session?.conversation_id) : [];
    this.sessions = mergeSessions(this.sessions, fresh, this.now());
    this.batches = Array.isArray(data?.batches) ? data.batches : [];
    const live = new Set(fresh.map((session) => session.conversation_id));
    for (const id of [...this.stopping]) if (!live.has(id)) this.stopping.delete(id);
    // A request decided elsewhere (the chat, another tab) or ended with its turn: its dialog closes
    const waiting = new Set(fresh.flatMap((session) => (session.permissions || [])
      .map((request) => request.request_id)));
    for (const id of [...this.asked]) {
      if (!waiting.has(id)) {
        this.asked.delete(id);
        this.permissions.dismiss?.(id);
      }
    }
  }

  // ---------------------------------------------------------------- views

  render() {
    if (!this.body) return;
    const nowMs = this.now();
    this.summary.textContent = !this.loaded ? t("Looking at the sessions…")
      : this.failed ? t("The engine does not answer: trying again…") : summaryText(this.sessions, this.stopping);
    this.live?.classList[this.failed ? "add" : "remove"]("offline");
    const cards = ordered(this.sessions, this.stopping, nowMs).map((session) => this.card(session, nowMs));
    const strip = this.batches.length ? el("section.agb-batches", { "aria-label": t("Batches") },
      this.batches.map((batch) => this.batchCard(batch))) : null;
    const counts = countsOf(this.sessions, this.stopping);
    this.dialog?.dialog?.classList?.[counts.waiting ? "add" : "remove"]("agb-needs-you");
    const sessions = cards.length ? el("div.agb-grid", {}, cards) : this.loaded ? this.emptyView() : null;
    this.body.replaceChildren(...[this.projects.view(), strip, sessions].filter(Boolean));
  }

  emptyView() {
    return el("div.agb-empty", {}, [
      el("span.agb-empty-ring", { "aria-hidden": "true" }),
      el("p", { text: t("Start a task in any chat, or several with carlegid batch: each one gets its card here.") }),
    ]);
  }

  /** @param {import("./agents_map_board_view.js").Session} session @param {number} nowMs */
  card(session, nowMs) {
    const id = session.conversation_id;
    const status = statusOf(session, this.stopping);
    const ended = status === "finished";
    const title = session.title || t("Untitled chat");
    const diff = diffParts(session);
    const chips = [
      diff ? el("span.agb-chip.agb-diff", { title: t("What this turn changed so far") }, [
        diff.added ? el("span.agb-added", { text: diff.added }) : null,
        diff.removed ? el("span.agb-removed", { text: diff.removed }) : null,
        el("span", { text: diff.files }),
      ]) : null,
      session.agents ? el("button.agb-chip.agb-agents", { type: "button", title: t("Open the agents map of this chat"),
        text: session.agents === 1 ? t("1 sub-agent") : t("{count} sub-agents", { count: session.agents }),
        onclick: () => this.showAgents(session) }) : null,
      session.batch ? el("span.agb-chip.agb-batch", { title: session.batch.branch || "",
        text: t("batch {title} · item {n}", { title: session.batch.title || session.batch.id,
          n: session.batch.n ?? "?" }) }) : null,
      session.model ? el("span.agb-chip.agb-model", { text: session.model }) : null,
    ].filter(Boolean);
    return el(`article.agb-card.${status}`, { "data-session": id, "aria-label": `${title}: ${statusText(status)}` }, [
      el("header.agb-card-head", {}, [
        el(`span.agm-dot.${status}`, { "aria-hidden": "true" }),
        el("button.agb-title", { type: "button", text: title, title: t("Open this chat"),
          onclick: () => this.openChat(id) }),
        el(`span.agb-state.${status}`, { text: statusText(status) }),
      ]),
      el("p.agb-step", { text: ended ? t("Its turn ended.") : stepText(session) }),
      el("p.agb-facts", {}, [
        el("span.agb-elapsed", { "data-session": id, text: formatDuration(elapsedOf(session, nowMs)) }),
        el("span", { text: ` · ${tokensText(session)}` }),
      ]),
      chips.length ? el("div.agb-chips", {}, chips) : null,
      ...(session.permissions || []).slice(0, 1).map((request) => this.needsYou(session, request)),
      el("div.agb-actions", {}, [
        el("button.agm-button", { type: "button", text: t("Open"), onclick: () => this.openChat(id) }),
        !ended && status !== "stopping" ? el("button.agm-button.danger", { type: "button", text: t("Stop"),
          title: t("Stop this turn, as the Stop button of its chat does"), onclick: () => this.stop(id) }) : null,
      ]),
    ]);
  }

  /** The permission request waiting, and the way to the chat's own dialog. */
  needsYou(session, request) {
    const more = (session.permissions || []).length - 1;
    return el("div.agb-needs", { role: "group", "aria-label": t("Needs your OK") }, [
      el("p.agb-needs-title", { text: t("{tool} asks for your OK", { tool: request.tool || "" }) }),
      el("p.agb-needs-line", { text: permissionLine(request) }),
      more > 0 ? el("p.agb-note", { text: t("and {count} more after this one", { count: more }) }) : null,
      el("button.agm-button.primary", { type: "button", text: t("Approve…"),
        title: t("See the request with every choice its chat offers"), onclick: () => this.approve(request) }),
    ]);
  }

  batchCard(batch) {
    const groups = batchGroups(batch);
    const total = Math.max(1, groups.total);
    const part = (name, count) => (count ? el(`span.agb-bar-part.${name}`, { style: `flex-grow: ${count}` }) : null);
    return el(`div.agb-batch-card.${batch.state || "running"}`, {}, [
      el("p.agb-batch-title", { text: t("Batch {title}", { title: batch.title || batch.id }) }),
      el("div.agb-bar", { role: "img", "aria-label": batchLine(batch),
        title: `${Math.round((groups.done / total) * 100)}%` },
        [part("done", groups.done), part("failed", groups.failed), part("running", groups.running),
          part("queued", groups.queued)].filter(Boolean)),
      el("p.agb-note", { text: batch.state === "no_news"
        ? `${batchLine(batch)} · ${t("no news from its CLI")}` : batchLine(batch) }),
    ]);
  }

  /** Only the elapsed times move between two looks. */
  tick() {
    if (!this.body) return;
    const nowMs = this.now();
    for (const node of this.body.querySelectorAll("span.agb-elapsed")) {
      const session = this.sessions.find((known) => known.conversation_id === node.getAttribute("data-session"));
      if (session && !session.endedAt) node.textContent = formatDuration(elapsedOf(session, nowMs));
    }
  }

  // ---------------------------------------------------------------- actions

  openChat(id) {
    const controller = this.options.controller;
    this.close();
    if (this.options.openChat) return this.options.openChat(id);
    if (controller?.openConversation) return controller.openConversation(id);
    location.hash = `#/c/${id}`;                 // main.js opens a #/c/<id> address
    return null;
  }

  /** The chat's own stop: its Stop button when it is the chat on screen, else the same route. */
  async stop(id) {
    this.stopping.add(id);
    this.render();
    try {
      const controller = this.options.controller;
      if (controller?.stop && appState.get?.("currentConversationId") === id) await controller.stop();
      else if (this.client.stop) await this.client.stop(id);
      else await this.client.request(`/api/chat/${encodeURIComponent(id)}/stop`, { method: "POST" });
      showToast(t("Asked to stop: the turn ends at its next safe point"));
    } catch (error) {
      this.stopping.delete(id);
      showToast(String(error?.message || error), { error: true });
    }
    this.render();
    this.refresh();
  }

  /** The chat's own permission dialog for this request, translated as the chat translates it. */
  approve(request) {
    this.asked.add(request.request_id);
    this.permissions.show({ ...request,
      summary: tEngine(request.summary || "", request.summary_key, request.summary_params),
      warning: request.warning ? tEngine(request.warning, request.warning_key, request.warning_params) : "" });
  }

  /** The decision, through the chat's route; then a fresh look. */
  async resolve(requestId, decision, content = null) {
    try {
      if (this.client.resolvePermission) return await this.client.resolvePermission(requestId, decision, content);
      return await this.client.request(`/api/permissions/${requestId}`,
        { method: "POST", body: content ? { decision, content } : { decision } });
    } finally {
      this.asked.delete(requestId);
      this.refresh();
    }
  }

  /** The chat's agents map over the board (a message for the chat's next turn goes through that chat). */
  showAgents(session) {
    const id = session.conversation_id;
    const controller = this.options.controller;
    const current = appState.get?.("currentConversationId") === id;
    const send = (text) => (current ? controller?.send({ text })
      : Promise.resolve(controller?.openConversation?.(id)).then(() => controller?.send({ text })));
    return (this.options.openMap || openAgentsMap)(this.client, { chat: id, title: () => session.title || "",
      send: controller ? send : undefined });
  }
}

/**
 * Opens the board (once: a second call brings the open one back). Its catalog and stylesheets load first.
 * @param {any} client @param {BoardOptions} [options]
 */
export async function openAgentsBoard(client, options = {}) {
  if (shown?.dialog) return shown;
  await Promise.all([loadPageCatalog("agents_map"), loadStyles()]);
  shown = new AgentsBoard(client, options);
  return shown.open();
}

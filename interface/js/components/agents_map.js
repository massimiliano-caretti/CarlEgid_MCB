// @ts-check
/**
 * The agents map (AGM-1): every sub-agent of the chat on one page, opened by the count of the Agents-L pill
 * (agents_badge.js). Loaded on the first opening with its stylesheet (css/agents_map.css) and its translations
 * (i18n/pages/agents_map); nothing of it at start-up. The engine side is engine/api/routes/chat/agent_map.py.
 *
 *   map         "N agents · choose one to see what it did"; the root card on the left (the chat: its name, who
 *               answers in it, the model and the tokens in its context); a tree drawn with lines to one card per
 *               agent it started and, further right, the agents those started; each card: a status dot (green
 *               working, grey finished, amber waiting for an answer, red failed, orange stopped or stopping), its
 *               title, time · tokens. Scrolls for dozens of agents; Stop all and Clear finished in the header
 *   card        an agent's details over the map (agents_map_detail.js), its transcript one click further
 *   live        one Server-Sent Events stream (GET .../agents/stream, its agent when a card is open), closed when
 *               the map closes or the tab is in the background; the elapsed times tick locally once a second
 *   phone       under PHONE_WIDTH the tree becomes an indented list (css/agents_map.css)
 */

import { getAssistantName, t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { appState } from "../state/app_state.js";
import { el } from "../utils/dom.js";
import "../utils/sse_stream.js";
import { formatTokens } from "./activity_line.js";
import { detailCard, timeFacts, transcriptView } from "./agents_map_detail.js";
import { openDialog } from "./dialog.js";
import { showToast } from "./toast.js";
import { cardLine, isRunning, mergeAgents, mergeStep, statusOf, titleOf, treeOf } from "./agents_map_view.js";

const STYLE_ID = "agents-map-style";
const TICK_MS = 1000;
const RETRY_MS = 3000;
export const PHONE_WIDTH = 640;

/** @type {AgentsMap | null} */
let shown = null;

function loadStyle() {
  if (document.getElementById(STYLE_ID)) return Promise.resolve();
  return new Promise((resolve) => {
    document.head.append(el("link", { id: STYLE_ID, rel: "stylesheet", href: "css/agents_map.css", onload: resolve, onerror: resolve }));
  });
}

const base = (chat) => `/api/chat/${encodeURIComponent(chat)}/agents`;

/** Reads the map's stream until it ends or `signal` aborts; onEvent(data) for every event (data.type names it). */
export async function followStream(client, chat, agent, onEvent, signal) {
  const query = agent ? `?agent=${encodeURIComponent(agent)}` : "";
  const response = await fetch(client.url(`${base(chat)}/stream${query}`), { headers: client.authHeaders(), signal, cache: "no-store" });
  if (!response.ok || !response.body) throw new Error(response.statusText || String(response.status));
  await globalThis.CarlEgidSse.readStream(response.body, (message) => {
    if (message.data) onEvent(JSON.parse(message.data));
  });
}

/**
 * @typedef {{chat: string, title?: () => string, context?: () => ({used?: number, window?: number}|null),
 *   send?: (text: string) => any, onCount?: (count: number) => void, follow?: typeof followStream,
 *   now?: () => number}} MapOptions
 */

export class AgentsMap {
  /** @param {any} client @param {MapOptions} options */
  constructor(client, options) {
    this.client = client;
    this.chat = options.chat;
    this.options = options;
    this.follow = options.follow || followStream;
    this.now = options.now || (() => Date.now());
    this.agents = /** @type {any[]} */ ([]);
    this.root = { title: "", model: "" };
    this.offset = 0;                       // browser seconds - engine seconds
    this.view = "map";                     // "map" | "detail" | "transcript"
    this.selected = "";
    this.detail = /** @type {any} */ (null);
    this.expanded = new Set();
    this.draft = "";
    this.sending = false;
    this.notice = "";
    this.reader = /** @type {AbortController | null} */ (null);
    this.following = "";
    this.timer = null;
    this.retry = null;
    this.dialog = /** @type {any} */ (null);
    this.onVisibility = () => this.syncStream();
  }

  engineNow() {
    return this.now() / 1000 - this.offset;
  }

  async open() {
    const shownAt = await this.client.request(base(this.chat)).catch(() => null);
    if (shownAt) this.load(shownAt);
    const stopAll = el("button.agm-head-button", { type: "button", text: t("Stop all"), onclick: () => this.stopAll() });
    const clear = el("button.agm-head-button", { type: "button", text: t("Clear finished"), onclick: () => this.clearFinished() });
    this.headButtons = { stopAll, clear };
    this.dialog = openDialog(/** @type {any} */ ({ title: t("Agents map"), wide: true, headerExtra: el("div.agm-head-actions", {}, [stopAll, clear]),
      onClose: () => this.closed() }));
    this.dialog.dialog.classList.add("agents-map-dialog");
    this.summary = el("p.agm-summary", { "aria-live": "polite" });
    this.body = el("div.agm-body");
    this.dialog.body.replaceChildren(this.summary, this.body);
    this.render();
    this.timer = setInterval(() => this.tick(), TICK_MS);
    document.addEventListener("visibilitychange", this.onVisibility);
    this.syncStream();
    return this;
  }

  /** The first answer of GET .../agents. */
  load(data) {
    if (typeof data?.now === "number") this.offset = this.now() / 1000 - data.now;
    this.root = { title: data?.root?.title || "", model: data?.root?.model || "" };
    this.agents = Array.isArray(data?.agents) ? data.agents : [];
  }

  closed() {
    this.stopStream();
    if (this.timer) clearInterval(this.timer);
    if (this.retry) clearTimeout(this.retry);
    this.timer = this.retry = null;
    document.removeEventListener("visibilitychange", this.onVisibility);
    if (shown === this) shown = null;
  }

  close() {
    this.dialog?.close();
  }

  // ---------------------------------------------------------------- stream

  /** One stream while the map is open and the tab visible: the open card's agent followed. */
  syncStream() {
    const wanted = this.view === "map" ? "" : this.selected;
    const visible = !(typeof document !== "undefined" && document.hidden);
    if (!this.dialog || !visible) {
      this.stopStream();
      return;
    }
    if (this.reader && this.following === wanted) return;
    this.stopStream();
    const reader = new AbortController();
    this.reader = reader;
    this.following = wanted;
    this.follow(this.client, this.chat, wanted, (data) => this.onEvent(data), reader.signal)
      .catch(() => {})
      .finally(() => {
        if (this.reader !== reader) return;            // replaced or stopped on purpose
        this.reader = null;
        if (this.dialog && !reader.signal.aborted) this.retry = setTimeout(() => { this.retry = null; this.syncStream(); }, RETRY_MS);
      });
  }

  stopStream() {
    const reader = this.reader;
    this.reader = null;
    this.following = "";
    reader?.abort();
  }

  /** An event of the map's stream. */
  onEvent(data) {
    if (typeof data?.now === "number") this.offset = this.now() / 1000 - data.now;
    if (data.type === "agent_board") this.agents = data.agents || [];
    else if (data.type === "agent_update") this.agents = mergeAgents(this.agents, data.agents);
    else if (data.type === "agent_gone") this.agents = this.agents.filter((agent) => agent.id !== data.id);
    else if (data.type === "agent_detail" && data.agent?.id === this.selected) this.detail = data.agent;
    else if (data.type === "agent_step" && data.id === this.selected && this.detail) {
      this.detail = { ...this.detail, steps: mergeStep(this.detail.steps || [], data.step) };
    } else return;
    if (this.detail && data.type === "agent_update") {
      const fresh = (data.agents || []).find((agent) => agent.id === this.selected);
      const ended = fresh && isRunning(this.detail) && !isRunning(fresh);
      if (fresh) {
        const result = fresh.result && fresh.result.length > (this.detail.result || "").length ? fresh.result : this.detail.result;
        this.detail = { ...this.detail, ...fresh, result, steps: this.detail.steps };
      }
      if (ended) this.loadDetail(this.selected);          // its whole result and how it takes a message now
    }
    if (data.type === "agent_gone" && data.id === this.selected) this.view = "map";
    this.render();
  }

  // ---------------------------------------------------------------- views

  render() {
    if (!this.body) return;
    const count = this.agents.length;
    this.summary.textContent = count ? t("{count} agents · choose one to see what it did", { count })
      : t("No agent in this chat yet: they appear here when CarlEgid starts them.");
    this.headButtons.stopAll.hidden = !this.agents.some(isRunning);
    this.headButtons.clear.hidden = !this.agents.some((agent) => !isRunning(agent));
    this.options.onCount?.(count);                 // the pill's count follows the map (a dismissal, a new agent)
    const top = this.body.scrollTop || 0;
    const atEnd = top + (this.body.clientHeight || 0) >= (this.body.scrollHeight || 0) - 8;
    if (this.view !== "map" && this.detail) this.renderDetail();
    else this.body.replaceChildren(this.mapView());
    // A redraw keeps the reading place; a live transcript read at its end follows the new steps
    this.body.scrollTop = this.view === "transcript" && atEnd ? (this.body.scrollHeight || 0) : top;
  }

  rootCard() {
    const context = this.options.context?.() || null;
    const model = appState.get?.("model") || this.root.model;
    const used = context?.used ? t("{tokens} tokens in context", { tokens: formatTokens(context.used) }) : "";
    const title = this.options.title?.() || this.root.title || t("This chat");
    return el("div.agm-card.agm-root", { "aria-label": title }, [
      el("span.agm-dot.root", { "aria-hidden": "true" }),
      el("span.agm-card-title", { text: title }),
      el("span.agm-card-line", { text: [getAssistantName(), model, used].filter(Boolean).join(" · ") }),
    ]);
  }

  agentCard(agent) {
    const status = statusOf(agent);
    return el(`button.agm-card.agm-agent.${status}`, { type: "button", "data-agent-id": agent.id,
      title: agent.task || titleOf(agent), onclick: () => this.select(agent.id) }, [
      el(`span.agm-dot.${status}`, { "aria-hidden": "true" }),
      el("span.agm-card-title", { text: titleOf(agent) }),
      el("span.agm-card-line", { text: cardLine(agent, this.engineNow()) }),
    ]);
  }

  branch(agent, children) {
    const kids = children.get(agent.id) || [];
    return el("li.agm-branch", {}, [this.agentCard(agent),
      kids.length ? el("ul.agm-children", {}, kids.map((kid) => this.branch(kid, children))) : null]);
  }

  mapView() {
    const { roots, children } = treeOf(this.agents);
    return el("div.agm-scroll", {}, [el("div.agm-tree", {}, [
      el("div.agm-root-slot", {}, [this.rootCard()]),
      roots.length ? el("ul.agm-children.agm-top", {}, roots.map((agent) => this.branch(agent, children))) : null,
    ])]);
  }

  renderDetail() {
    const state = { agent: this.detail, agents: this.agents, chatTitle: this.options.title?.() || this.root.title || t("This chat"),
      now: this.engineNow(), offset: this.offset, expanded: this.expanded, draft: this.draft, sending: this.sending,
      notice: this.notice };
    const actions = {
      back: () => this.back(), transcript: () => this.show("transcript"), stop: () => this.stop(this.selected),
      dismiss: () => this.dismiss(this.selected), send: (text) => this.send(text),
      draft: (text) => { this.draft = text; }, expand: (key) => { this.expanded.add(key); this.render(); },
    };
    const previous = this.body.firstElementChild || this.body.children?.[0] || null;
    const fresh = this.view === "transcript" ? transcriptView(state, actions) : detailCard(state, actions);
    keepFolds(previous, fresh);
    const typing = keepTyping(previous, fresh);
    this.body.replaceChildren(fresh);
    typing?.();
  }

  /** The card of an agent: its details from the engine, then its stream. */
  async select(id) {
    this.selected = id;
    this.view = "detail";
    this.draft = this.notice = "";
    this.detail = this.agents.find((agent) => agent.id === id) || null;
    this.render();
    this.syncStream();
    await this.loadDetail(id);
  }

  /** The agent in full from the engine (on opening, and once when it ends: how it takes a message changes). */
  async loadDetail(id) {
    try {
      const answer = await this.client.request(`${base(this.chat)}/${encodeURIComponent(id)}`);
      if (this.selected === id && answer?.agent) {
        this.detail = { ...answer.agent, steps: answer.agent.steps || [] };
        this.render();
      }
    } catch (_) { /* gone meanwhile: the stream says so */ }
  }

  show(view) {
    this.view = view;
    this.render();
  }

  back() {
    if (this.view === "transcript") return this.show("detail");
    this.view = "map";
    this.selected = "";
    this.detail = null;
    this.render();
    this.syncStream();
  }

  /** Only the elapsed times move between two events. */
  tick() {
    if (!this.body || !this.agents.some(isRunning)) return;
    const now = this.engineNow();
    for (const card of this.body.querySelectorAll("button.agm-agent")) {
      const agent = this.agents.find((known) => known.id === card.getAttribute("data-agent-id"));
      const line = card.querySelector("span.agm-card-line");
      if (agent && line && isRunning(agent)) line.textContent = cardLine(agent, now);
    }
    if (this.view !== "map" && this.detail && isRunning(this.detail)) {
      const line = this.body.querySelector("p.agm-fact-time");
      if (line) line.textContent = timeFacts(this.detail, now);
    }
  }

  // ---------------------------------------------------------------- actions

  async stop(id) {
    try {
      await this.client.request(`${base(this.chat)}/${encodeURIComponent(id)}/stop`, { method: "POST" });
      showToast(t("Asked to stop: it ends at its next step"));
    } catch (error) { showToast(String(error?.message || error)); }
  }

  async stopAll() {
    try {
      const answer = await this.client.request(`${base(this.chat)}/stop`, { method: "POST" });
      showToast(t("{count} agents asked to stop", { count: answer?.stopped?.length || 0 }));
    } catch (error) { showToast(String(error?.message || error)); }
  }

  async dismiss(id) {
    try {
      await this.client.request(`${base(this.chat)}/${encodeURIComponent(id)}`, { method: "DELETE" });
      this.agents = this.agents.filter((agent) => agent.id !== id && agent.parent !== id);
      this.back();
    } catch (error) { showToast(String(error?.message || error)); }
  }

  async clearFinished() {
    try {
      await this.client.request(base(this.chat), { method: "DELETE" });
      this.agents = this.agents.filter(isRunning);
      this.render();
    } catch (error) { showToast(String(error?.message || error)); }
  }

  /** A message to the open agent: its inbox, or the chat's next message (the existing continuation). */
  async send(text) {
    const message = String(text || "").trim();
    if (!message || this.sending) return;
    this.sending = true;
    this.render();
    try {
      const answer = await this.client.request(`${base(this.chat)}/${encodeURIComponent(this.selected)}/message`,
        { method: "POST", body: { text: message } });
      if (answer?.via === "chat") {
        if (appState.get?.("busy")) throw new Error(t("Wait for CarlEgid to finish answering"));
        this.options.send?.(answer.text || message);
        this.notice = t("Sent in the chat.");
      } else {
        this.notice = t("Delivered: it reads it at its next step.");
      }
      this.draft = "";
    } catch (error) {
      this.notice = String(error?.message || error);
    } finally {
      this.sending = false;
      this.render();
    }
  }
}

/**
 * The message being written survives a redraw: the same box moves into the new card, its focus and caret restored
 * (returned as a function to call once the new card is in place).
 */
function keepTyping(previous, fresh) {
  const old = previous?.querySelector?.("textarea.agm-message");
  const slot = fresh.querySelector("textarea.agm-message");
  if (!old || !slot) return null;
  const focused = typeof document !== "undefined" && document.activeElement === old;
  const [start, end] = [old.selectionStart, old.selectionEnd];
  old.value = slot.value;                       // the draft as the map keeps it (empty after a message was sent)
  slot.replaceWith(old);
  return () => {
    if (!focused) return;
    old.focus();
    try { old.setSelectionRange(start, end); } catch (_) { /* not a text box any more */ }
  };
}

/** The folded sections a redraw would close stay open, by position. */
function keepFolds(previous, fresh) {
  if (!previous || typeof previous.querySelectorAll !== "function") return;
  const opened = [...previous.querySelectorAll("details")].map((node) => Boolean(node.open));
  [...fresh.querySelectorAll("details")].forEach((node, index) => { if (opened[index]) node.open = true; });
}

/**
 * Opens the map of a chat (once: a second call brings the open one back). Its catalog and stylesheet load first.
 * @param {any} client @param {MapOptions} options
 */
export async function openAgentsMap(client, options) {
  if (!options?.chat) {
    showToast(t("Open a chat first"));
    return null;
  }
  if (shown && shown.chat === options.chat && shown.dialog) return shown;
  shown?.close();
  await Promise.all([loadPageCatalog("agents_map"), loadStyle()]);
  shown = new AgentsMap(client, options);
  return shown.open();
}

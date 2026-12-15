/**
 * Configurable status line under the message box (Settings > Interface): the user picks which items it shows.
 *
 *   model    the model of the last answer (or the one chosen in the top bar)
 *   context  context in use of the last model call ("9.8k/16k")
 *   branch   git branch of the chat's code project
 *   time     time cost of the chat: the time CarlEgid spent answering (local models cost time, not money),
 *            with the last answer in brackets
 *
 * Nothing is chosen by default: the line is hidden and the interface is exactly as before. The items come from data
 * the interface already receives (the chat events, the saved message statistics, the git state of the project): no
 * new engine request, apart from the git state when "branch" is chosen and the chat has a project.
 *
 * "Your status line script" (status_line_script.js): the first line of the owner's own script
 * (interface.status_line_command), registered by the status bar itself.
 *
 * Other components add their own items with registerStatusItem({ id, label, text, observe }) (e.g. a working-memory
 * clock): `text()` returns the text to show ("" = nothing now), `observe(event)` sees every chat event; calling the
 * `refresh` returned by registerStatusItem redraws the line. A registered item appears in the settings list too.
 * A component that only follows the chat events, with no item of this line (the status segments of the interface
 * mods, interface_mods_status.js), passes its observer to observeChatEvents(observer) instead.
 *
 * statusParts() is pure (tested with node).
 */

import { mark, t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { formatContext, formatDuration } from "./activity_line.js";
import { startScriptStatus } from "./status_line_script.js";

export const BUILTIN_STATUS_ITEMS = [
  { id: "model", label: mark("Model") },
  { id: "context", label: mark("Context in use") },
  { id: "branch", label: mark("Git branch") },
  { id: "time", label: mark("Time spent answering") },
];

const registered = new Map();         // id -> { id, label, text, observe }
const redrawers = new Set();          // the status bars on the page
const followers = new Set();          // observeChatEvents: they see every chat event, with no item of the line

/** Every chat event reaches `observer` too (an error of it never breaks the chat). Returns a function that stops it. */
export function observeChatEvents(observer) {
  followers.add(observer);
  return () => followers.delete(observer);
}

/** Adds an item to the status line (and to its settings). Returns a function that redraws the line. */
export function registerStatusItem(item) {
  if (!item || !item.id || BUILTIN_STATUS_ITEMS.some((builtin) => builtin.id === item.id)) {
    throw new Error(`status item id not valid: ${item?.id}`);
  }
  registered.set(item.id, item);
  const refresh = () => redrawers.forEach((redraw) => redraw());
  refresh();
  return refresh;
}

/** Every item the user can choose: the built-in ones, then the registered ones. */
export function statusItems() {
  return [...BUILTIN_STATUS_ITEMS, ...[...registered.values()].map(({ id, label }) => ({ id, label }))];
}

/**
 * The parts to show, in the order the user chose them: [{ id, text }]. data: { model, context: {used, window}, branch,
 * chatSeconds, lastSeconds }; an item without data is left out (the line never shows an empty label).
 */
export function statusParts(selected, data, translate = (text, params) => text.replace(/\{(\w+)\}/g, (_, k) => params?.[k] ?? "")) {
  const parts = [];
  for (const id of Array.isArray(selected) ? selected : []) {
    let text = "";
    if (id === "model") text = data.model === "auto" ? translate("Auto") : (data.model || "");
    else if (id === "context") text = data.context ? formatContext(data.context.used, data.context.window) : "";
    else if (id === "branch") text = data.branch ? `⎇ ${data.branch}` : "";
    else if (id === "time") {
      if (data.chatSeconds > 0) {
        text = data.lastSeconds > 0 && data.lastSeconds !== data.chatSeconds
          ? translate("{total} answering (last {last})", { total: formatDuration(data.chatSeconds), last: formatDuration(data.lastSeconds) })
          : translate("{total} answering", { total: formatDuration(data.chatSeconds) });
      }
    } else if (registered.has(id)) {
      try { text = String(registered.get(id).text() || ""); } catch (_) { text = ""; }
    }
    if (text) parts.push({ id, text });
  }
  return parts;
}

/** Seconds CarlEgid spent on the saved answers of a chat (message statistics). */
export function chatSeconds(messages) {
  return (messages || []).reduce((sum, message) => sum + (Number(message?.stats?.turn?.elapsed_s) || 0), 0);
}

export class StatusBar {
  /** @param {{ client: EngineClient, element: HTMLElement }} options */
  constructor({ client, element }) {
    this.client = client;
    this.root = element;
    this.model = null;              // model of the last answer of this chat
    this.context = null;            // last context_usage event
    this.branch = "";
    this.liveSeconds = 0;           // elapsed time of the turn in progress
    this.lastSeconds = 0;
    this.finishedSeconds = 0;       // answers finished since the chat was opened (their saved statistics arrive later)
    this.savedSeconds = null;       // time of the saved answers when the chat was opened
    this.branchFor = null;          // conversation id the branch was read for
    redrawers.add(() => this.render());
    if (!registered.has("script")) startScriptStatus(client, registerStatusItem);   // the owner's own script
    appState.on("preferences", () => { this.loadBranch(); this.render(); });
    appState.on("messages", (messages) => {
      if (this.savedSeconds === null) this.savedSeconds = chatSeconds(messages);
      this.render();
    });
    appState.on("currentConversationId", () => {
      this.model = null; this.context = null; this.branch = ""; this.branchFor = null;
      this.liveSeconds = 0; this.lastSeconds = 0; this.finishedSeconds = 0; this.savedSeconds = null;
      this.loadBranch();
      this.render();
    });
    this.render();
  }

  selected() {
    const chosen = appState.get("preferences").statusLine;
    return Array.isArray(chosen) ? chosen : [];
  }

  /** Every chat event (chat_controller.js eventObservers): the data of the built-in items and of the registered ones. */
  observe(event) {
    for (const item of registered.values()) {
      try { item.observe?.(event); } catch (_) { /* an extra item must never break the chat */ }
    }
    for (const follower of followers) {
      try { follower(event); } catch (_) { /* nor a follower */ }
    }
    if (!this.selected().length) return;
    if (event.type === "message_start" && event.model) this.model = event.model;
    else if (event.type === "context_usage") this.context = { used: event.used, window: event.window };
    else if (event.type === "activity") {
      if (event.phase === "done") {
        this.lastSeconds = Number(event.turn?.elapsed_s ?? event.elapsed_s) || 0;
        this.finishedSeconds += this.lastSeconds;
        this.liveSeconds = 0;
        this.branchFor = null;
        this.loadBranch();                        // a turn may have created or switched a branch
      } else {
        this.liveSeconds = Number(event.elapsed_s) || 0;
      }
    } else return;
    this.render();
  }

  async loadBranch() {
    const conversation = appState.get("currentConversation");
    const id = appState.get("currentConversationId");
    if (!this.selected().includes("branch") || !id || !conversation?.code_folder || this.branchFor === id) return;
    this.branchFor = id;
    try {
      const state = await this.client.gitState(id);
      if (appState.get("currentConversationId") !== id) return;
      this.branch = state.repo ? (state.branch || t("(detached)")) : "";
    } catch (_) {
      this.branch = "";
    }
    this.render();
  }

  render() {
    const selected = this.selected();
    const saved = this.savedSeconds ?? chatSeconds(appState.get("messages"));
    const preferences = appState.get("preferences");
    const parts = selected.length ? statusParts(selected, {
      model: this.model || preferences.model,
      context: this.context,
      branch: this.branch,
      chatSeconds: saved + this.finishedSeconds + this.liveSeconds,
      lastSeconds: this.liveSeconds || this.lastSeconds,
    }, t) : [];
    this.root.hidden = !parts.length;
    this.root.replaceChildren(...parts.map((part) => {
      const span = document.createElement("span");
      span.className = `status-item status-${part.id}`;
      span.textContent = part.text;
      return span;
    }));
  }
}

/**
 * Memory clock of the chat bar (next to the context meter): what the next message finds already in memory.
 *
 * Two layers, both local (they cost time, never money): the chat's model loaded in RAM/VRAM, with the PRECISE
 * minutes left before Ollama unloads it (its own /api/ps expiry, not an estimate), and the conversation in the
 * model's cache (warm: a fast reply; cold: the conversation is re-read). The engine answers from /api/ps and from
 * its record of which chat each model's cache holds (engine/llm/residency/warm_state.py): asking never loads a model.
 *
 * The state is fetched when a chat opens, when a turn ends, when the tab comes back to the foreground and every
 * POLL_MS while the tab is visible; between fetches the countdown runs locally (once a second). The first fetch of
 * a chat just opened also gives the context meter that chat's last known fill (onContext; null hides it). Hidden
 * for a new chat (nothing measured yet), when the setting `interface.memory_clock` is off or when the engine knows
 * no model for the chat, and while the model is unloaded (the owner, 2026-11-16: the "Model off" pill says it).
 */

import { el, icon } from "../utils/dom.js";
import { t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";

const POLL_MS = 60000;
const TICK_MS = 1000;
const AFTER_TURN_MS = 1500;          // the end of a turn: the engine has sent its last requests
const MODEL_POWER_EVENT = "carlegid:model-power";     // from the Model pill (model_pill.js)
const MODEL_MEMORY_EVENT = "carlegid:model-memory";   // to the Model pill: the chat's model loaded or not

/** "24 min" / "45 s" (floor: a countdown never shows more than is left). */
/** The short label of the row, as in Claude: "20m", "45s" (the owner, 2026-11-16; the tooltip keeps "20 min"). */
export function shortLeft(seconds) {
  const left = Math.max(0, Math.floor(Number(seconds) || 0));
  return left >= 60 ? `${Math.floor(left / 60)}m` : `${left}s`;
}

export function formatLeft(seconds) {
  const left = Math.max(0, Math.floor(Number(seconds) || 0));
  return left >= 60 ? t("{minutes} min", { minutes: Math.floor(left / 60) }) : t("{seconds} s", { seconds: left });
}

/** {label, lines, warm, level} of a state from the engine at `secondsLeft` (null: not counting down). */
export function clockParts(state, secondsLeft) {
  const lines = [];
  let label;
  let level;
  if (state.busy) {
    label = t("in use");
    level = "busy";
    lines.push(t("Model in use: the countdown starts when the answer ends"));
  } else if (state.loaded === null || state.loaded === undefined) {
    label = "?";
    level = "unknown";
    lines.push(t("Ollama could not be asked: memory state unknown"));
  } else if (!state.loaded || (secondsLeft !== null && secondsLeft <= 0)) {
    label = t("unloaded");
    level = "unloaded";
    lines.push(t("Model unloaded — the next message reloads it"));
  } else if (state.kept) {
    label = t("loaded");
    level = "loaded";
    lines.push(t("Model in memory (kept loaded, no expiry)"));
  } else {
    label = secondsLeft === null ? t("loaded") : shortLeft(secondsLeft);
    level = "loaded";
    lines.push(secondsLeft === null ? t("Model in memory") : t("Model in memory: {time}", { time: formatLeft(secondsLeft) }));
  }
  const warm = Boolean(state.warm) && level !== "unloaded";
  if (warm) lines.push(t("Chat warm: fast reply"));
  else if (state.reload_tokens) {
    lines.push(t("Chat cold: the conversation will be re-read (~{tokens} tokens)",
      { tokens: Number(state.reload_tokens).toLocaleString() }));
  } else lines.push(t("Chat cold: the next message re-reads the conversation"));
  if (state.model) lines.unshift(state.model);
  return { label, lines, warm, level };
}

export class MemoryClock {
  /**
   * root: the empty container in the chat bar; onContext({used, window}): the last known context fill of a chat
   * just opened. now: clock in ms (tests).
   */
  constructor(client, root, { onContext = null, now = () => Date.now() } = {}) {
    this.client = client;
    this.root = root;
    this.onContext = onContext;
    this.now = now;
    this.state = null;
    this.deadline = null;          // browser ms at which the model unloads (null: not counting down)
    this.conversationId = null;
    this.seq = 0;
    this.ticker = null;
    this.poller = null;
    // A small clock in front of the minutes, as in Claude (the owner, 2026-11-16); warm / cold colours it
    this.dot = el("span.memory-dot", { "aria-hidden": "true" },
      [icon('<circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/>')]);
    this.text = el("span.memory-text");
    root.classList.add("memory-clock");
    root.setAttribute("role", "status");
    root.tabIndex = 0;
    root.replaceChildren(this.dot, this.text);
    root.hidden = true;
    appState.on("currentConversationId", (id) => this.setConversation(id));
    appState.on("busy", (busy) => {
      if (busy) this.render();
      else this.refreshSoon(AFTER_TURN_MS);
    });
    document.addEventListener?.("visibilitychange", () => { if (!document.hidden) this.refresh(); });
    // The Model pill (model_pill.js) loaded / unloaded the model: read the state again at once
    document.addEventListener?.(MODEL_POWER_EVENT, () => this.refresh());
    this.setConversation(appState.get("currentConversationId"));
    this.render();                  // a new chat too: the clock is in the row from the start
    appState.on("config", () => this.render());
  }

  get enabled() {
    return appState.get("config")?.memory_clock !== false;
  }

  setConversation(id) {
    if (id === this.conversationId) return;
    this.conversationId = id || null;
    this.state = null;
    this.deadline = null;
    this.render();
    this.refresh({ opened: true });
  }

  refreshSoon(delay) {
    setTimeout(() => this.refresh(), delay);
  }

  /** Asks the engine (opened: the chat was just opened, its last context fill goes to the context meter). */
  async refresh({ opened = false } = {}) {
    const id = this.conversationId;
    const seq = ++this.seq;
    if (!id || !this.enabled) {
      this.stopPolling();
      this.render();
      return;
    }
    let state;
    try {
      state = await this.client.warmState(id);
    } catch (_) {
      state = null;                  // the chat bar keeps the last known state (an error toast would be noise)
    }
    if (seq !== this.seq || id !== this.conversationId) return;      // another chat (or a newer fetch) won
    if (state) this.apply(state, { opened });
    this.startPolling();
  }

  apply(state, { opened = false } = {}) {
    this.state = state;
    this.deadline = typeof state.seconds_left === "number" ? this.now() + state.seconds_left * 1000 : null;
    // A chat just opened: the meter shows ITS last known fill (none yet: hidden), unless a live turn feeds it
    if (opened && this.onContext && !appState.get("busy")) this.onContext(state.context || null);
    if (typeof state.loaded === "boolean") {
      document.dispatchEvent?.(new CustomEvent(MODEL_MEMORY_EVENT, { detail: { loaded: state.loaded } }));
    }
    this.render();
  }

  secondsLeft() {
    return this.deadline === null ? null : Math.max(0, (this.deadline - this.now()) / 1000);
  }

  render() {
    const state = this.state;
    const show = Boolean(this.conversationId && this.enabled && state && state.enabled !== false && state.model);
    // Always in the row while the clock is on (the owner, 2026-11-16): a new chat, with nothing cached yet, shows "0m"
    this.root.hidden = !this.enabled || (state && state.enabled === false);
    if (!show) {
      this.stopTicking();
      this.text.textContent = "0m";
      this.root.className = "memory-clock cold unloaded";
      this.root.title = t("Chat cold: the next message re-reads the conversation");
      return;
    }
    const busy = Boolean(appState.get("busy"));
    const left = this.secondsLeft();
    const parts = clockParts({ ...state, busy: busy || state.busy }, left);
    this.text.textContent = parts.label;
    this.root.className = `memory-clock ${parts.warm ? "warm" : "cold"} ${parts.level}`;
    this.root.title = parts.lines.join("\n");
    this.root.setAttribute("aria-label", parts.lines.join(". "));
    if (left !== null && left > 0 && !busy) this.startTicking();
    else this.stopTicking();
    if (left === 0 && !busy && state.loaded && !this.expiredChecked) {
      this.expiredChecked = true;   // the expiry passed: ask once whether another request kept the model
      this.refresh();
    } else if (left !== 0) this.expiredChecked = false;
    this.root.hidden = false;      // shown in every state, also "unloaded" (the owner, 2026-11-16, evening)
  }

  startTicking() {
    if (!this.ticker) this.ticker = setInterval(() => this.render(), TICK_MS);
  }

  stopTicking() {
    if (this.ticker) clearInterval(this.ticker);
    this.ticker = null;
  }

  startPolling() {
    if (this.poller) return;
    this.poller = setInterval(() => { if (!document.hidden) this.refresh(); }, POLL_MS);
  }

  stopPolling() {
    if (this.poller) clearInterval(this.poller);
    this.poller = null;
  }
}

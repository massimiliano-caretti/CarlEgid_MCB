// @ts-check
/**
 * The top bar's live token meter (the owner, 2026-12-10), just before the results inbox: how fast the models read
 * (prompt tokens per second) and write (generated tokens per second), for every model call of this engine — chats,
 * agents, the editors, /v1 clients — from GET /api/system/token-speed (engine/llm/speeds/inference_metrics.py
 * speed_now, memory only, a few microseconds).
 *
 *   writing  live: the pieces streamed over the last seconds (one piece is about one token)
 *   reading  measured: an engine reports its prompt-reading time only when a call ends, so the newest call's figure;
 *            while a call is still reading its prompt the reading half glows ("reading now")
 *
 * Polled every second while a model works, every few seconds when idle, never while the tab is hidden. Owner only
 * (like the Metrics page): any other account never sees it. A click opens the live metrics page (#/metrics).
 */

import { t } from "../i18n/index.js";
import { el, icon } from "../utils/dom.js";

const PATH = "/api/system/token-speed";
const FAST_MS = 1000;             // a model is working (or stopped a moment ago)
const SLOW_MS = 5000;             // idle
const RECENT_S = 8;               // after a call ends, keep polling fast for a few seconds
const TWEEN_MS = 450;
const READ_ICON = '<path d="M4 4h10a4 4 0 0 1 4 4v12"/><path d="M4 4v14a2 2 0 0 0 2 2h12"/><path d="m8 10 3 3 3-3"/><path d="M11 13V7"/>';
const WRITE_ICON = '<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"/>';

/** @param {number | null | undefined} value */
export function formatRate(value) {
  if (value === null || value === undefined || !Number.isFinite(value)) return "–";
  if (value >= 10000) return `${Math.round(value / 1000)}k`;
  if (value >= 1000) return `${(value / 1000).toFixed(1)}k`;
  if (value < 10) return value.toFixed(1);
  return String(Math.round(value));
}

/**
 * @typedef {{ phase: string, running: number, writing_tokens_per_s: number | null,
 *   reading_tokens_per_s: number | null, reading_tokens: number | null, last_writing_tokens_per_s: number | null,
 *   model: string | null, idle_s: number | null, calls: number }} Speed
 */

export class TokenSpeed {
  /** @param {any} client  @param {HTMLElement} anchor  the element the meter goes just before (the results inbox) */
  constructor(client, anchor) {
    this.client = client;
    this.timer = 0;
    this.stopped = false;
    this.reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;
    this.readValue = el("b.token-speed-value");
    this.writeValue = el("b.token-speed-value");
    this.read = el("span.token-speed-part.token-speed-read", {}, [icon(READ_ICON), this.readValue]);
    this.write = el("span.token-speed-part.token-speed-write", {}, [el("span.token-speed-dot"), icon(WRITE_ICON),
      this.writeValue]);
    this.root = el("button.token-speed.idle", { type: "button", hidden: true, onclick: () => { location.hash = "#/metrics"; } },
      [this.read, this.write, el("span.token-speed-unit", {}, [t("tok/s")])]);
    /** @type {Record<string, {shown: number | null, frame: number}>} */
    this.tweens = { read: { shown: null, frame: 0 }, write: { shown: null, frame: 0 } };
    anchor.before(this.root);
    document.addEventListener("visibilitychange", () => { if (!document.hidden && !this.stopped) this.poll(); });
  }

  start() { this.poll(); }

  async poll() {
    window.clearTimeout(this.timer);
    if (this.stopped || document.hidden) return;
    /** @type {Speed | null} */
    let speed = null;
    try {
      speed = await this.client.request(PATH);
    } catch (error) {
      const status = /** @type {{status?: number}} */ (error).status;
      if (status === 401 || status === 403 || status === 404) { this.stopped = true; this.root.hidden = true; return; }
    }
    if (speed) this.show(speed);
    const busy = speed && (speed.phase !== "idle" || (speed.idle_s !== null && speed.idle_s < RECENT_S));
    this.timer = window.setTimeout(() => this.poll(), busy ? FAST_MS : SLOW_MS);
  }

  /** @param {Speed} speed */
  show(speed) {
    this.root.hidden = false;
    const writing = speed.phase === "writing";
    const writeRate = writing ? speed.writing_tokens_per_s : speed.last_writing_tokens_per_s;
    this.tween("write", this.writeValue, writeRate);
    this.tween("read", this.readValue, speed.reading_tokens_per_s);
    this.root.classList.toggle("writing", writing);
    this.root.classList.toggle("reading", speed.phase === "reading");
    this.root.classList.toggle("idle", speed.phase === "idle");
    this.root.title = describe(speed, writeRate);
    this.root.setAttribute("aria-label", this.root.title);
  }

  /** @param {string} name  @param {HTMLElement} target  @param {number | null} value */
  tween(name, target, value) {
    const state = this.tweens[name];
    cancelAnimationFrame(state.frame);
    if (value === null || state.shown === null || this.reduced) {
      state.shown = value;
      target.textContent = formatRate(value);
      return;
    }
    const from = state.shown, began = performance.now();
    const step = (/** @type {number} */ now) => {
      const share = Math.min(1, (now - began) / TWEEN_MS);
      state.shown = from + (value - from) * (1 - (1 - share) ** 3);
      target.textContent = formatRate(state.shown);
      if (share < 1) state.frame = requestAnimationFrame(step);
    };
    state.frame = requestAnimationFrame(step);
  }
}

/** @param {Speed} speed  @param {number | null} writeRate */
function describe(speed, writeRate) {
  const lines = [];
  if (speed.phase === "reading") lines.push(t("Reading the prompt now"));
  lines.push(speed.reading_tokens_per_s === null ? t("Reading: not measured yet")
    : t("Reading: {rate} tokens/s (newest call, {tokens} new tokens)",
      { rate: formatRate(speed.reading_tokens_per_s), tokens: speed.reading_tokens ?? "?" }));
  lines.push(writeRate === null ? t("Writing: not measured yet")
    : speed.phase === "writing" ? t("Writing: {rate} tokens/s now", { rate: formatRate(writeRate) })
      : t("Writing: {rate} tokens/s (newest call)", { rate: formatRate(writeRate) }));
  if (speed.model) lines.push(t("Model: {model}", { model: speed.model }));
  if (speed.running > 1) lines.push(t("{count} model calls running", { count: speed.running }));
  lines.push(t("Click: live metrics"));
  return lines.join("\n");
}

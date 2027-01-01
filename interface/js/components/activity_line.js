/**
 * Live activity line of a streaming answer ("✻ Thinking… 34 s · ↓ 1.2k tokens · 9.8k/16k · Stop").
 *
 * Fed by the "activity" events of the engine (engine/agents/runs/activity/): phase, elapsed time, output
 * tokens, context gauge. The elapsed time keeps ticking between two events (one per second at most);
 * every redraw is batched in one animation frame. The spinner is pure CSS (still with reduced motion).
 * When the turn ends the line is removed and the answer gets a compact footer ("34 s · 2.1k tokens · 12 t/s").
 *
 * The formatting helpers have no DOM dependency (tested with node).
 */

import { el } from "../utils/dom.js";
import { mark, t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { appearanceOf } from "../state/appearance.js";

const CONTEXT_WARNING = 0.8;        // gauge amber above 80% of the context
const CONTEXT_DANGER = 0.95;        // red above 95%
const TICK_MS = 1000;
// The engine sends a heartbeat every second while a phase lasts: after this much silence the time stops
// being extrapolated and the line says so (a stalled stream must not look alive)
export const STALE_AFTER_S = 5;

/** Text of each phase (translated with t() where it is shown). */
const PHASE_TEXTS = {
  queued: mark("Queued…"),
  loading_model: mark("Loading the model…"),
  reading_prompt: mark("Reading the prompt…"),
  thinking: mark("Thinking…"),
  writing: mark("Writing…"),
  working: mark("Working…"),
  waiting_permission: mark("Waiting for your permission…"),
  waiting_gpu: mark("Waiting for the GPU…"),
  compacting: mark("Compacting the context…"),
  verifying: mark("Verifying…"),
  reviewing: mark("Reviewing the result…"),
};

// While the model only thinks or works, the line may show one playful word per turn instead (Appearance > "Playful
// words while thinking", on by default); the plain phase stays in its tooltip
export const PLAYFUL_WORDS = [
  mark("Pondering…"), mark("Mulling it over…"), mark("Connecting the dots…"), mark("Untangling…"),
  mark("Weighing the options…"), mark("Puzzling it out…"), mark("Tinkering…"), mark("Brewing ideas…"),
];
const PLAYFUL_PHASES = new Set([PHASE_TEXTS.thinking, PHASE_TEXTS.working]);

/** The template to show: the turn's playful word in place of the plain thinking / working text, when chosen. */
export function shownPhase(template, word, playful) {
  return playful && word && PLAYFUL_PHASES.has(template) ? word : template;
}

// ---------------------------------------------------------------------------
// Formatting helpers (pure)
// ---------------------------------------------------------------------------

/** 830 -> "830", 1234 -> "1.2k", 16384 -> "16k", 2500000 -> "2.5M". */
export function formatTokens(value) {
  const n = Math.max(0, Math.round(Number(value) || 0));
  if (n < 1000) return String(n);
  if (n < 10000) return `${trimZero((n / 1000).toFixed(1))}k`;
  if (n < 999500) return `${Math.round(n / 1000)}k`;
  if (n < 10000000) return `${trimZero((n / 1000000).toFixed(1))}M`;
  return `${Math.round(n / 1000000)}M`;
}

function trimZero(text) {
  return text.endsWith(".0") ? text.slice(0, -2) : text;
}

/** 7.4 -> "7 s", 125 -> "2 min 05 s", 3720 -> "1 h 02 min". */
export function formatDuration(seconds) {
  const total = Math.max(0, Math.floor(Number(seconds) || 0));
  if (total < 60) return `${total} s`;
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  if (hours) return `${hours} h ${String(minutes).padStart(2, "0")} min`;
  return `${minutes} min ${String(total % 60).padStart(2, "0")} s`;
}

/** 12.34 -> "12", 3.27 -> "3.3" (tokens per second). */
export function formatRate(value) {
  const rate = Number(value) || 0;
  if (rate <= 0) return "";
  return rate >= 10 ? String(Math.round(rate)) : trimZero(rate.toFixed(1));
}

/** Level of the context gauge: "" (fine), "warning" (>80%), "danger" (>95%). */
export function contextLevel(used, window) {
  if (!window || !used) return "";
  const ratio = used / window;
  if (ratio > CONTEXT_DANGER) return "danger";
  if (ratio > CONTEXT_WARNING) return "warning";
  return "";
}

/** "9.8k/16k", "15.8k/16k" (the used part keeps one decimal up to 100k; empty without a known context size). */
export function formatContext(used, window) {
  if (!window || !used) return "";
  const n = Math.round(Number(used) || 0);
  const shown = n >= 1000 && n < 100000 ? `${trimZero((n / 1000).toFixed(1))}k` : formatTokens(n);
  return `${shown}/${formatTokens(window)}`;
}

/** English template and parameters of the phase text (the caller translates with t()). */
export function phaseText(activity) {
  const phase = String(activity?.phase || "working");
  if (phase.startsWith("tool:")) {
    return { template: mark("Running {name}…"), params: { name: activity.tool || phase.slice(5) } };
  }
  if ((phase === "verifying" || phase === "reviewing") && (activity.detail || activity.progress)) {
    const progress = activity.progress && activity.progress.total ? `${activity.progress.done}/${activity.progress.total}` : "";
    const detail = [activity.detail, progress].filter(Boolean).join(" ");
    return phase === "verifying"
      ? { template: mark("Verifying: {detail}…"), params: { detail } }
      : { template: mark("Reviewing: {detail}…"), params: { detail } };
  }
  return { template: PHASE_TEXTS[phase] || PHASE_TEXTS.working, params: null };
}

/**
 * Elapsed time to show, given the last value received and the seconds since it arrived: it keeps ticking
 * for at most STALE_AFTER_S, then it freezes and the line is "stale".
 */
export function activityTiming(elapsedS, silenceS) {
  const silence = Math.max(0, Number(silenceS) || 0);
  const stale = silence > STALE_AFTER_S;
  return { elapsed: (Number(elapsedS) || 0) + Math.min(silence, STALE_AFTER_S), stale, silence };
}

/** "Thought for 12 s · 830 tokens". */
export function thoughtSummary(stats, translate = (text, params) => fill(text, params)) {
  if (!stats || stats.seconds == null) return "";
  const base = translate(mark("Thought for {duration}"), { duration: formatDuration(stats.seconds) });
  return stats.tokens ? `${base} · ${translate(mark("{count} tokens"), { count: formatTokens(stats.tokens) })}` : base;
}

/** "34 s · 2.1k tokens · 12 t/s" (· the evidence label when a check ran). */
const AUTO_EFFORT_LABELS = { fast: mark("Low"), normal: mark("Medium"), deep: mark("High"), heavy: mark("Max") };   // Claude's names

// EV-3: the answer's evidence label, from the checks that ran in its turn (engine/agents/review/evidence_label.py)
const EVIDENCE_LABELS = {
  verified: mark("Verified by a check"), supported: mark("Supported by sources"),
  partly_supported: mark("Partly supported"), not_checked: mark("Not checked"),
  not_answerable: mark("Not answerable from the sources"),
};

export function turnFooter(stats, translate = (text, params) => fill(text, params)) {
  if (!stats) return "";
  const parts = [formatDuration(stats.elapsed_s)];
  if (stats.output_tokens) parts.push(translate(mark("{count} tokens"), { count: formatTokens(stats.output_tokens) }));
  const rate = formatRate(stats.tokens_per_s);
  if (rate) parts.push(`${rate} t/s`);
  // Automatic effort: the level chosen for this turn (engine/agents/strategy/difficulty.py)
  if (stats.effort?.requested === "auto" && AUTO_EFFORT_LABELS[stats.effort.effort]) {
    parts.push(translate(mark("Auto: {effort}"), { effort: translate(AUTO_EFFORT_LABELS[stats.effort.effort]) }));
  }
  const evidence = EVIDENCE_LABELS[stats.evidence?.label];
  if (evidence) parts.push(translate(evidence));                // no label when no check ran (a plain chat)
  return parts.join(" · ");
}

function fill(text, params) {
  return params ? text.replace(/\{(\w+)\}/g, (match, name) => (Object.hasOwn(params, name) ? String(params[name]) : match)) : text;
}

// ---------------------------------------------------------------------------
// The line
// ---------------------------------------------------------------------------

export class ActivityLine {
  /** @param {{onStop?: Function}} options */
  constructor({ onStop } = {}) {
    this.state = null;
    this.receivedAt = 0;
    this.frame = null;
    this.timer = null;
    this.word = PLAYFUL_WORDS[Math.floor(Math.random() * PLAYFUL_WORDS.length)];     // one per turn
    this.spinner = el("span.activity-spinner", { "aria-hidden": "true", text: "✻" });
    this.phase = el("span.activity-phase");
    this.meta = el("span.activity-meta");
    this.gauge = el("span.activity-gauge", { hidden: true });
    this.stop = onStop
      ? el("button.activity-stop", { type: "button", text: t("Stop"), title: t("Stop {assistant}"), onclick: () => onStop() })
      : null;
    this.root = el("div.activity-line", { role: "status", "aria-live": "off" },
      [this.spinner, this.phase, this.meta, this.gauge, this.stop].filter(Boolean));
  }

  /** New activity event (or the local start of a turn, before the engine sends one). */
  update(activity) {
    this.state = activity;
    this.receivedAt = performance.now();
    this.root.dataset.phase = String(activity.phase || "").split(":")[0];
    this.schedule();
    if (!this.timer) this.timer = setInterval(() => this.schedule(), TICK_MS);
  }

  schedule() {
    if (this.frame) return;
    this.frame = requestAnimationFrame(() => {
      this.frame = null;
      this.render();
    });
  }

  render() {
    const activity = this.state;
    if (!this.root.isConnected) {                      // the turn view was replaced (chat redrawn): stop ticking
      clearInterval(this.timer);
      this.timer = null;
      return;
    }
    if (!activity) return;
    const { template, params } = phaseText(activity);
    const shown = shownPhase(template, this.word, appearanceOf(appState.get("preferences")).statusWords === "playful");
    this.phase.textContent = t(shown, params);
    this.phase.title = activity.label || activity.detail || (shown === template ? "" : t(template));
    const { elapsed, stale, silence } = activityTiming(activity.elapsed_s, (performance.now() - this.receivedAt) / 1000);
    this.root.classList.toggle("stale", stale);
    const parts = [formatDuration(elapsed)];
    if (activity.output_tokens) parts.push(`↓ ${t("{count} tokens", { count: formatTokens(activity.output_tokens) })}`);
    if (activity.thinking_tokens) parts.push(t("{count} thinking", { count: formatTokens(activity.thinking_tokens) }));
    if (stale) parts.push(t("no news from the engine for {duration}", { duration: formatDuration(silence) }));
    const label = activity.phase?.startsWith("tool:") && activity.label ? activity.label : "";
    this.meta.textContent = `(${parts.join(" · ")})${label ? ` ${label}` : ""}`;
    const used = activity.context_used || activity.prompt_tokens;
    const gauge = formatContext(used, activity.num_ctx);
    this.gauge.hidden = !gauge;
    if (gauge) {
      this.gauge.textContent = gauge;
      this.gauge.dataset.level = contextLevel(used, activity.num_ctx);
      this.gauge.title = t("Context in use: about {used} of {window} tokens", { used, window: activity.num_ctx });
    }
  }

  /** End of the turn: timers stopped, the line removed. */
  destroy() {
    clearInterval(this.timer);
    this.timer = null;
    if (this.frame) cancelAnimationFrame(this.frame);
    this.frame = null;
    this.root.remove();
  }
}

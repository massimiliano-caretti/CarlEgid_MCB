// @ts-check
/**
 * The words and states of the live metrics page (metrics_page.js): how a number is written, what it means in plain
 * words (EXPLAIN, shown on hover and focus and read by screen readers) and whether it is ok, worth watching or bad
 * (judge: the state, with a sentence saying why). A value the engine did not report is a dash (NO_VALUE), never a guess.
 *
 *   number(v, digits) / rate(v) / duration(ms) / seconds(s) / share(r) / megabytes(mb) / count(n)
 *   judge(rule, value)        {state: "ok" | "watch" | "bad" | "none", why}
 *   RULES                     the thresholds (the legend's tooltip lists them)
 *   STATE_ICONS               a shape per state: the colour never carries the meaning alone
 */

import { currentLocale, mark, t } from "../i18n/index.js";

/** A value the engine did not report (nothing measured yet, or a part that is off): a dash, never a guess (owner
 * 2026-12-10: "unknown" everywhere read as a fault; the tile's note and tooltip say why it is empty). */
export const NO_VALUE = "—";
export const STATE_ICONS = { ok: "✓", watch: "▲", bad: "✕", none: "·" };
export const STATE_NAMES = { ok: mark("Good"), watch: mark("Watch"), bad: mark("Bad"), none: mark("No state") };

const formatters = new Map();
function formatter(digits) {
  const key = `${currentLocale()}/${digits}`;
  if (!formatters.has(key)) {
    formatters.set(key, new Intl.NumberFormat(currentLocale(), { maximumFractionDigits: digits,
      minimumFractionDigits: 0 }));
  }
  return formatters.get(key);
}

/** @param {any} value */
export const known = (value) => typeof value === "number" && Number.isFinite(value);

/** @param {any} value @param {number} [digits] */
export function number(value, digits = 1) {
  return known(value) ? formatter(digits).format(value) : NO_VALUE;
}

/** Whole counts, compact above 100,000 (128.4K). @param {any} value */
export function count(value) {
  if (!known(value)) return NO_VALUE;
  if (Math.abs(value) >= 100000) {
    return new Intl.NumberFormat(currentLocale(), { notation: "compact", maximumFractionDigits: 1 }).format(value);
  }
  return formatter(0).format(value);
}

/** @param {any} value */
export const rate = (value) => (known(value) ? `${number(value, value < 10 ? 1 : 0)} tok/s` : NO_VALUE);

/** "840 ms", "2.4 s", "3 min 05 s". @param {any} ms */
export function duration(ms) {
  if (!known(ms) || ms < 0) return NO_VALUE;
  if (ms < 10) return `${number(ms, 1)} ms`;
  if (ms < 1000) return `${number(ms, 0)} ms`;
  if (ms < 60000) return `${number(ms / 1000, 1)} s`;
  const whole = Math.round(ms / 1000);
  return `${Math.floor(whole / 60)} min ${String(whole % 60).padStart(2, "0")} s`;
}

/** @param {any} value */
export const seconds = (value) => (known(value) ? duration(value * 1000) : NO_VALUE);

/** A share 0..1 as "61%". @param {any} value @param {number} [digits] */
export const share = (value, digits = 0) => (known(value) ? `${number(value * 100, digits)}%` : NO_VALUE);

/** @param {any} mb */
export function megabytes(mb) {
  if (!known(mb)) return NO_VALUE;
  return mb >= 1024 ? `${number(mb / 1024, 1)} GB` : `${number(mb, 0)} MB`;
}

/** @param {any} bytes */
export const bytes = (bytes) => (known(bytes) ? megabytes(bytes / 1048576) : NO_VALUE);

/** "12:04:31" of an epoch in seconds. @param {any} epoch */
export function clock(epoch) {
  if (!known(epoch)) return NO_VALUE;
  return new Date(epoch * 1000).toLocaleTimeString(currentLocale(), { hour: "2-digit", minute: "2-digit",
    second: "2-digit" });
}

/**
 * The thresholds: higher = a larger value is better. ok / watch are the limits of the good and the watch bands;
 * unit names how the limits are written in the "why" sentence.
 */
export const RULES = {
  speed: { higher: true, ok: 15, watch: 5, show: rate },
  ttft: { higher: false, ok: 1, watch: 5, show: seconds },
  itl: { higher: false, ok: 0.07, watch: 0.2, show: seconds },
  queue: { higher: false, ok: 0.5, watch: 5, show: seconds },
  acceptance: { higher: true, ok: 0.6, watch: 0.3, show: share },
  cache: { higher: true, ok: 0.5, watch: 0.2, show: share },
  success: { higher: true, ok: 0.99, watch: 0.9, show: share },
  vram: { higher: false, ok: 0.85, watch: 0.95, show: share },
  kv: { higher: false, ok: 0.8, watch: 0.95, show: share },
  ram: { higher: false, ok: 0.85, watch: 0.95, show: share },
  temperature: { higher: false, ok: 75, watch: 85, show: (v) => `${number(v, 0)} °C` },
  experts: { higher: true, ok: 0.8, watch: 0.5, show: share },
};

/**
 * The state of a value under a rule, and why in one sentence. No value: "none" (nothing to judge).
 * @param {keyof typeof RULES} name @param {any} value
 */
export function judge(name, value) {
  const rule = RULES[name];
  if (!rule || !known(value)) return { state: "none", why: t("Nothing measured yet") };
  const params = { value: rule.show(value), ok: rule.show(rule.ok), watch: rule.show(rule.watch) };
  if (rule.higher) {
    if (value >= rule.ok) return { state: "ok", why: t("Good: {value} is at least {ok}", params) };
    if (value >= rule.watch) return { state: "watch", why: t("Watch: {value} is below {ok}", params) };
    return { state: "bad", why: t("Bad: {value} is below {watch}", params) };
  }
  if (value <= rule.ok) return { state: "ok", why: t("Good: {value} is at most {ok}", params) };
  if (value <= rule.watch) return { state: "watch", why: t("Watch: {value} is above {ok}", params) };
  return { state: "bad", why: t("Bad: {value} is above {watch}", params) };
}

/** What each number means, in plain words (keys used by metrics_view.js and metrics_sections.js). */
export const EXPLAIN = {
  live: mark("Tokens the models are writing per second right now, over the last 3 seconds, every model call together."),
  turnSpeed: mark("Writing speed: tokens written per second of the engine's own writing time (prompt reading apart)."),
  promptSpeed: mark("Prompt reading speed: only the new tokens the engine really read, not the ones its cache held."),
  ttft: mark("Time to first token: from a call's start to the first piece of its answer (half the calls were faster)."),
  ttftP90: mark("Nine calls in ten got their first token within this time."),
  itl: mark("Inter-token latency: the time between two pieces of an answer while it is being written."),
  e2e: mark("End-to-end: a model call from its start to its last token."),
  queue: mark("Time a call waited for the GPU (an image or video generation held it) before the engine was asked."),
  prefill: mark("The engine's own time reading the prompt."),
  decode: mark("The engine's own time writing the answer."),
  load: mark("Time spent loading the model into memory before the call could start."),
  acceptance: mark("Speculative decoding: the share of the drafted tokens the model kept. Higher means more speed."),
  drafted: mark("Tokens a drafter (MTP, n-gram lookup, a draft model, DFlash 2) proposed ahead of the model."),
  accepted: mark("Drafted tokens the model checked and kept."),
  speedup: mark("Writing speed with this drafter divided by the same model's speed without one."),
  running: mark("Model calls in progress now."),
  waiting: mark("Chat turns waiting for a free turn slot, and API requests waiting for the GPU."),
  requests: mark("Model calls finished since the engine started."),
  success: mark("Share of the finished calls that ended well (a call stopped by you is not a failure)."),
  errors: mark("Calls that failed."),
  stopped: mark("Calls stopped before the end (your stop, or a repetition guard)."),
  promptTokens: mark("Prompt tokens of the finished calls."),
  generated: mark("Tokens the models wrote."),
  cacheHit: mark(
    "Prompt cache: the share of the prompt tokens the engine already held, so it did not read them again."),
  queried: mark("Prompt tokens of the calls whose engine says what its cache held."),
  hits: mark("Prompt tokens found in the cache."),
  kv: mark("KV cache: the share of the context memory in use (llama-server's slots, vLLM, Strata)."),
  contextFill: mark("How full a turn's context window is: its prompt plus the answer so far."),
  gpuUtil: mark("How busy the GPU is, in percent of the time."),
  vram: mark("Video memory in use on the GPU, against its total."),
  temperature: mark("GPU temperature. Over about 85 °C most cards slow down to cool off."),
  power: mark("Power the GPU draws now, against its limit."),
  clocks: mark("GPU core and memory clocks now (the core's highest clock in brackets)."),
  cpu: mark("How busy the processor is, every core together."),
  ram: mark("Memory of this computer in use, against its total."),
  processes: mark("CarlEgid and every process it started (servers, kernels, tools): their memory and processor use."),
  holders: mark("Who holds the GPU now: model requests, a generation, training or a calibration."),
  resident: mark("Models loaded now: CarlEgid's own, or another program's."),
  moe: mark("Mixture-of-Experts placement: which layers keep their experts on the GPU and which in RAM."),
  expertHit: mark("Strata: the share of the experts the model asked for that were already in VRAM."),
  pcie: mark("Strata: the share of the experts read from RAM over PCIe during the call."),
  blobs: mark("Strata: expert blocks read from RAM and from the model file during the last request."),
  cost: mark("Time the engine spent preparing this page's data."),
};

/** The plain-words explanation of a key (EXPLAIN), translated. @param {string} key */
export const explain = (key) => t(EXPLAIN[key]);

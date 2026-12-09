// @ts-check
/**
 * The live metrics page's building blocks and its first two groups (metrics_page.js puts them together):
 *
 *   tile()          a number with its label, its state (icon + word + colour), a line under it and maybe a chart;
 *                   focusable, its plain-words explanation shown on hover and focus and read by screen readers
 *   table()         a table whose header is made once (its explanations stay focusable) and whose rows change
 *   buildNow()      "Now": live speed, time to first token, drafting acceptance, GPU, large and first; then a row of
 *                   small numbers (running, waiting, calls, success, cache hits, prompt speed, the refresh's cost)
 *   buildSpeed()    "Speed and latency": the percentiles, the TTFT / ITL / end-to-end histograms, each engine's
 *                   numbers side by side
 *
 * Each build returns {node, update(snapshot, page)}: the nodes are made once and updated in place.
 */

import { mark, t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { motionReduced } from "../utils/motion.js";
import { histogram, meter, ring, sparkline } from "./metrics_charts.js";
import {
  STATE_ICONS, STATE_NAMES, count, duration, explain, judge, known, megabytes, number, rate, seconds, share,
} from "./metrics_format.js";

let ids = 0;
/** @param {string} prefix */
export const nextId = (prefix) => `${prefix}-${++ids}`;

/** True when numbers should change at once (the app's setting or the system's preference). */
export function motionOff() {
  return motionReduced() || Boolean(globalThis.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches);
}

const frames = new WeakMap();
/** Writes a number, counting from the shown one when motion is allowed. */
function writeNumber(node, from, to, format) {
  globalThis.cancelAnimationFrame?.(frames.get(node));
  if (motionOff() || !known(from) || !known(to) || from === to || typeof requestAnimationFrame !== "function") {
    node.textContent = format(to);
    return;
  }
  const start = performance.now();
  const step = (/** @type {number} */ now) => {
    const k = Math.min(1, (now - start) / 450);
    node.textContent = format(from + (to - from) * (1 - (1 - k) ** 3));
    if (k < 1) frames.set(node, requestAnimationFrame(step));
  };
  frames.set(node, requestAnimationFrame(step));
}

/** The state as icon + word (the colour is never alone). @param {string} state */
export function badge(state) {
  const node = el("span.metrics-badge");
  setBadge(node, state);
  return node;
}

/** @param {HTMLElement} node @param {string} state */
export function setBadge(node, state) {
  node.className = `metrics-badge state-${state}`;
  node.hidden = state === "none";
  node.replaceChildren(el("span.metrics-badge-icon", { "aria-hidden": "true", text: STATE_ICONS[state] || "" }),
    el("span", { text: t(STATE_NAMES[state] || "") }));
}

/**
 * A number card. key: its explanation (metrics_format.js EXPLAIN). chart / extra: nodes under the number.
 * @param {{key: string, label: string, size?: string, chart?: {node: Element} | null, extra?: Node[]}} options
 */
export function tile({ key, label, size = "md", chart = null, extra = [] }) {
  const id = nextId("metrics-tile");
  const value = el("span.metrics-tile-value", { id: `${id}-value`, text: t("unknown") });
  const sub = el("span.metrics-tile-sub");
  const state = badge("none");
  const described = el("span.visually-hidden", { id: `${id}-why` });
  const node = el(`div.metrics-tile.size-${size}.state-none.unknown`, { tabindex: "0", role: "group",
    "aria-labelledby": `${id}-label ${id}-value`, "aria-describedby": `${id}-why` }, [
    el("div.metrics-tile-head", {}, [el("span.metrics-tile-label", { id: `${id}-label`, text: label }), state]),
    value, sub, chart?.node || null, ...extra, described]);
  /** @type {any} */
  let shown = null;

  /**
   * @param {{value?: any, format?: (v: any) => string, text?: string, sub?: string, state?: string, why?: string}} o
   */
  function set({ value: next = null, format = (v) => number(v), text, sub: line = "", state: now = "none", why = "" }) {
    if (text !== undefined) value.textContent = text;
    else writeNumber(value, shown, next, format);
    shown = text !== undefined ? null : next;
    node.classList.toggle("unknown", text === undefined && !known(next));
    sub.textContent = line;
    for (const name of ["ok", "watch", "bad", "none"]) node.classList.toggle(`state-${name}`, name === now);
    setBadge(state, now);
    const tip = [explain(key), now !== "none" ? why : ""].filter(Boolean).join("\n");
    node.setAttribute("data-tip", tip);
    described.textContent = tip;
  }
  return { node, set };
}

/**
 * A table: columns [{label, tip?, cell(row) → text or node, number?}]. update(rows, key) redraws the rows only when
 * their content changed (key: a string that says so; default the rows' JSON).
 * @param {{label: string, tip?: string, cell: (row: any) => any, number?: boolean}[]} columns
 * @param {{caption: string, empty: string}} options
 */
export function table(columns, { caption, empty }) {
  const body = el("tbody");
  const none = el("p.metrics-empty", { text: empty });
  const node = el("div.metrics-table-box", {}, [el("div.metrics-scroll", {}, [el("table.metrics-table", {}, [
    el("caption.visually-hidden", { text: caption }),
    el("thead", {}, [el("tr", {}, columns.map((column) => el(`th${column.number ? ".number" : ""}`,
      column.tip ? { scope: "col", tabindex: "0", "data-tip": column.tip } : { scope: "col" },
      [column.label])))]), body])]), none]);
  let drawn = "";
  /** @param {any[]} rows @param {string} [key] */
  function update(rows, key) {
    const now = key ?? JSON.stringify(rows);
    none.hidden = rows.length > 0;
    node.classList.toggle("empty", !rows.length);
    if (now === drawn) return;
    drawn = now;
    body.replaceChildren(...rows.map((row) => el("tr", {}, columns.map((column) => {
      const cell = column.cell(row);
      return el(`td${column.number ? ".number" : ""}`, {}, [cell instanceof Node ? cell : String(cell ?? "")]);
    }))));
  }
  /** The sentence shown while there is no row (e.g. "not known now" instead of "none"). @param {string} text */
  function setEmpty(text) {
    if (none.textContent !== text) none.textContent = text;
  }
  return { node, update, body, setEmpty };
}

/** A titled group of the page. @param {string} id @param {string} title @param {string} intro @param {Node[]} body */
export function group(id, title, intro, body) {
  return el(`section.metrics-group#${id}`, { "aria-labelledby": `${id}-title` }, [
    el("h2.metrics-group-title", { id: `${id}-title`, text: title }),
    intro ? el("p.metrics-group-intro", { text: intro }) : null, ...body]);
}

/** The engine's name as people know it. @param {any} name */
export function engineName(name) {
  const names = { ollama: "Ollama", "llama-server": "llama-server", colibri: "colibrì", vllm: "vLLM",
    strata: "Strata", endpoint: t("endpoint"), unknown: t("unknown") };
  return names[String(name)] || String(name || t("unknown"));
}

/** Who asked: the chat, a background job or an API client. @param {any} client */
export function clientName(client) {
  if (client === "chat") return t("Chat");
  if (client === "background") return t("Background");
  return String(client || t("unknown"));
}

const tokensLine = (/** @type {any} */ part, /** @type {any} */ whole) =>
  t("{part} of {whole} tokens", { part: count(part), whole: count(whole) });

// ---------------------------------------------------------------- Now

/** "Now": the four numbers that matter most, large and first, and the pulse under them. */
export function buildNow() {
  const liveSpark = sparkline({ label: t("Live speed over the last minutes") });
  const live = tile({ key: "live", label: t("Live speed"), size: "hero", chart: liveSpark });
  const ttftSpark = sparkline({ label: t("Time to first token of the last calls") });
  const ttft = tile({ key: "ttft", label: t("Time to first token"), size: "hero", chart: ttftSpark });
  const acceptRing = ring({ size: 76 });
  const accept = tile({ key: "acceptance", label: t("Drafting acceptance"), size: "hero", chart: acceptRing });
  const gpuSpark = sparkline({ label: t("GPU use over the last minutes") });
  const vram = meter(t("Video memory in use"));
  const gpu = tile({ key: "gpuUtil", label: t("GPU"), size: "hero", chart: gpuSpark, extra: [vram.node] });
  const pulse = {
    running: tile({ key: "running", label: t("Running"), size: "sm" }),
    waiting: tile({ key: "waiting", label: t("Waiting"), size: "sm" }),
    requests: tile({ key: "requests", label: t("Calls"), size: "sm" }),
    success: tile({ key: "success", label: t("Success"), size: "sm" }),
    cache: tile({ key: "cacheHit", label: t("Prompt cache hits"), size: "sm" }),
    prompt: tile({ key: "promptSpeed", label: t("Prompt reading"), size: "sm" }),
    cost: tile({ key: "cost", label: t("Refresh cost"), size: "sm" }),
  };
  const node = el("section.metrics-now#metrics-now", { "aria-label": t("Now") }, [
    el("div.metrics-hero", {}, [live.node, ttft.node, accept.node, gpu.node]),
    el("div.metrics-pulse", {}, Object.values(pulse).map((part) => part.node))]);

  /** @param {any} snap @param {{history: (name: string) => any}} page */
  function update(snap, page) {
    const inference = snap.inference || {};
    const totals = inference.totals || {};
    const records = inference.records || [];
    const running = (inference.running || []).length;
    const liveRate = inference.live_tokens_per_s ?? (running ? null : 0);
    const liveHistory = page.history("live");
    liveHistory.push(liveRate);
    liveSpark.update(liveHistory.values, { describe: (last) => rate(last) });
    const lastCall = records.find((row) => known(row.tokens_per_s));
    const liveJudged = running ? judge("speed", liveRate) : { state: "none", why: "" };
    live.set({ value: liveRate, format: rate, state: liveJudged.state, why: liveJudged.why,
      sub: running ? t("Calls writing now: {count}", { count: running })
        : lastCall ? t("Idle · last call {speed}", { speed: rate(lastCall.tokens_per_s) }) : t("Idle") });

    const ttftView = inference.histograms?.ttft || {};
    const lastTtft = records.slice(0, 40).reverse().map((row) => (known(row.ttft_ms) ? row.ttft_ms / 1000 : null));
    ttftSpark.update(lastTtft, { describe: (last) => seconds(last) });
    const ttftJudged = judge("ttft", ttftView.p50);
    ttft.set({ value: ttftView.p50, format: seconds, state: ttftJudged.state, why: ttftJudged.why,
      sub: ttftView.count ? t("p50 · p90 {p90} · p99 {p99} · {count} measured", { p90: seconds(ttftView.p90),
        p99: seconds(ttftView.p99), count: count(ttftView.count) }) : t("No call measured yet") });

    const llama = snap.servers?.llama_server?.metrics || {};
    const strata = snap.servers?.strata || {};
    const acceptance = totals.acceptance ?? llama.acceptance ?? strata.acceptance ?? null;
    const drafted = totals.drafted || llama.spec_decode_num_draft_tokens_total || strata.drafts_offered || 0;
    const accepted = totals.drafted ? totals.accepted
      : llama.spec_decode_num_draft_tokens_total ? llama.spec_decode_num_accepted_tokens_total : strata.drafts_accepted;
    const acceptJudged = judge("acceptance", acceptance);
    acceptRing.update(acceptance, acceptJudged.state);
    accept.set({ value: acceptance, format: (v) => share(v), state: acceptJudged.state, why: acceptJudged.why,
      sub: drafted ? t("{accepted} of {drafted} drafted tokens kept", { accepted: count(accepted),
        drafted: count(drafted) }) : t("No drafter has run yet") });

    const devices = snap.monitor?.gpu?.devices || [];
    const device = devices[0] || {};
    const used = devices.reduce((sum, row) => sum + (row.memory_used_mb || 0), 0);
    const total = devices.reduce((sum, row) => sum + (row.memory_total_mb || 0), 0);
    const vramShare = total ? used / total : null;
    const vramJudged = judge("vram", vramShare);
    const heat = judge("temperature", device.temperature_c);
    const named = [[t("VRAM"), vramJudged], [t("Temperature"), heat]];
    const [worstName, worst] = named.find(([, item]) => item.state === "bad")
      || named.find(([, item]) => item.state === "watch") || named[0];
    const gpuHistory = page.history("gpu");
    gpuHistory.push(device.utilization_pct);
    gpuSpark.update(gpuHistory.values, { max: 100, describe: (last) => (known(last) ? `${last}%` : t("unknown")) });
    vram.update(vramShare, vramJudged.state, t("{used} of {total}", { used: megabytes(used), total:
      megabytes(total) }));
    gpu.set({ value: devices.length ? device.utilization_pct : null, format: (v) => `${number(v, 0)}%`,
      state: worst.state, why: `${worstName}: ${worst.why}`,
      sub: devices.length ? [t("VRAM {used} of {total}", { used: megabytes(used), total: megabytes(total) }),
        known(device.temperature_c) ? `${device.temperature_c} °C` : "",
        known(device.power_w) ? `${number(device.power_w, 0)} W` : ""].filter(Boolean).join(" · ")
        : t("No GPU card read on this computer") });

    const waiting = inference.waiting || {};
    pulse.running.set({ value: running, format: count });
    pulse.waiting.set({ value: waiting.total ?? null, format: count,
      sub: t("turn slot {turns} · GPU {gpu}", { turns: count(waiting.turn_slots ?? 0),
        gpu: count(waiting.gpu_admission ?? 0) }), state: waiting.total ? "watch" : "none",
      why: waiting.total ? t("Something waits: the turn slots or the GPU are busy") : "" });
    pulse.requests.set({ value: totals.requests ?? null, format: count,
      sub: t("{errors} failed · {stopped} stopped", { errors: count(totals.errors ?? 0),
        stopped: count(totals.stopped ?? 0) }) });
    const success = judge("success", totals.success_rate);
    pulse.success.set({ value: totals.success_rate, format: (v) => share(v, 1), ...success });
    const cache = judge("cache", totals.cache_hit_rate);
    pulse.cache.set({ value: totals.cache_hit_rate, format: (v) => share(v), ...cache,
      sub: totals.queried_tokens ? tokensLine(totals.cached_tokens, totals.queried_tokens) : "" });
    pulse.prompt.set({ value: totals.prompt_tokens_per_s, format: rate,
      sub: totals.fresh_tokens ? t("{tokens} new tokens read", { tokens: count(totals.fresh_tokens) }) : "" });
    pulse.cost.set({ value: snap.cost_ms, format: (v) => duration(v) });
  }
  return { node, update };
}

// ---------------------------------------------------------------- Speed and latency

const PERCENTILES = [["ttft", mark("Time to first token"), "ttft", "ttft"],
  ["itl", mark("Between tokens"), "itl", "itl"], ["e2e", mark("End to end"), "e2e", ""],
  ["queue", mark("Waiting for the GPU"), "queue", "queue"],
  ["prefill", mark("Prompt reading time"), "prefill", ""], ["decode", mark("Writing time"), "decode", ""],
  ["load", mark("Model loading"), "load", ""]];

/** "Speed and latency": percentiles, histograms, the engines side by side. */
export function buildSpeed() {
  const tiles = PERCENTILES.map(([name, label, key]) => [name, tile({ key, label: t(label) })]);
  const writing = tile({ key: "turnSpeed", label: t("Writing speed") });
  const reading = tile({ key: "promptSpeed", label: t("Prompt reading speed") });
  const charts = [["ttft", t("Time to first token")], ["itl", t("Between tokens")], ["e2e", t("End to end")]]
    .map(([name, label]) => {
      const chart = histogram({ label, show: seconds });
      const summary = el("p.metrics-hist-summary");
      const box = el("div.metrics-hist-box", { tabindex: "0", "data-tip": explain(name), role: "group",
        "aria-label": label }, [el("h3.metrics-chart-title", { text: label }), summary, chart.node]);
      return { name, chart, summary, box };
    });
  const engines = table([
    { label: t("Engine"), cell: (row) => engineName(row.name) },
    { label: t("Calls"), tip: explain("requests"), cell: (row) => count(row.requests), number: true },
    { label: t("Success"), tip: explain("success"), cell: (row) => share(row.success_rate, 1), number: true },
    { label: t("Writing"), tip: explain("turnSpeed"), cell: (row) => rate(row.tokens_per_s), number: true },
    { label: t("Prompt reading"), tip: explain("promptSpeed"), cell: (row) => rate(row.prompt_tokens_per_s),
      number: true },
    { label: t("Cache hits"), tip: explain("cacheHit"), cell: (row) => share(row.cache_hit_rate), number: true },
    { label: t("Acceptance"), tip: explain("acceptance"), cell: (row) => share(row.acceptance), number: true },
  ], { caption: t("Each engine since the engine started"), empty: t("No model call since the engine started") });
  const node = group("metrics-speed", t("Speed and latency"),
    t("Every model call since the engine started: the chat, background work and API clients."), [
      el("div.metrics-tiles", {}, [writing.node, reading.node, ...tiles.map(([, part]) => part.node)]),
      el("div.metrics-hists", {}, charts.map((part) => part.box)),
      el("h3.metrics-subtitle", { text: t("Engines side by side") }), engines.node]);

  /** @param {any} snap */
  function update(snap) {
    const inference = snap.inference || {};
    const views = inference.histograms || {};
    const totals = inference.totals || {};
    for (const [name, part] of tiles) {
      const view = views[name] || {};
      const rule = PERCENTILES.find((row) => row[0] === name)?.[3];
      const judged = rule ? judge(/** @type {any} */ (rule), view.p50) : { state: "none", why: "" };
      part.set({ value: view.count ? view.p50 : null, format: seconds, ...judged,
        sub: view.count ? t("p50 · p90 {p90} · {count} measured", { p90: seconds(view.p90),
          count: count(view.count) }) : t("Nothing measured yet") });
    }
    const speed = judge("speed", totals.tokens_per_s);
    writing.set({ value: totals.tokens_per_s, format: rate, ...speed,
      sub: totals.decode_tokens ? t("{tokens} tokens written", { tokens: count(totals.decode_tokens) }) : "" });
    reading.set({ value: totals.prompt_tokens_per_s, format: rate,
      sub: totals.fresh_tokens ? t("{tokens} new tokens over {time}", { tokens: count(totals.fresh_tokens),
        time: duration(totals.fresh_ms) }) : t("No new prompt token read yet") });
    for (const part of charts) {
      const view = views[part.name] || {};
      part.chart.update(view);
      part.summary.textContent = view.count ? t("p50 {p50} · p90 {p90} · p99 {p99}", { p50: seconds(view.p50),
        p90: seconds(view.p90), p99: seconds(view.p99) }) : "";
    }
    engines.update(Object.entries(inference.engines || {}).map(([name, row]) => ({ name, ...row })));
  }
  return { node, update };
}

export { tokensLine };

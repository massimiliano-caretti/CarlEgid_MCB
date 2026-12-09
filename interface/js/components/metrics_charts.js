// @ts-check
/**
 * The live metrics page's charts (metrics_page.js), hand-written SVG and HTML: no library, nothing from outside.
 * Every chart is made once and then updated in place (update(...)), so a refresh never moves the keyboard focus,
 * never restarts a hover and lets CSS animate the change (no animation when the motion is reduced:
 * css/metrics_page.css).
 *
 *   sparkline()      a line over a ~10% wash, the last value marked: the recent history of one number
 *   ring()           a ring filled to a share (drafting acceptance, cache hits), coloured by its state
 *   meter()          a horizontal bar filled to a share (VRAM, RAM, KV cache), role="meter" for screen readers
 *   histogram()      the buckets of a latency histogram, p50 / p90 marked, a hidden table for screen readers
 *   waterfall()      one call's time: waiting for the GPU, loading, reading the prompt, writing
 *   layerStrip()     a Mixture-of-Experts model's layers: experts on the GPU (filled) or in RAM (hatched)
 *   History          the last values of a number, kept in the page (the engine keeps no history for it)
 *
 * Marks follow the app's tokens: one accent hue for a single series, the status colours only for states (always
 * with an icon and a word: metrics_format.js), text in the text colours.
 */

import { mark, t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { known } from "./metrics_format.js";

const SVG = "http://www.w3.org/2000/svg";

/** @param {string} tag @param {Record<string, any>} [attributes] @param {any[]} [children] */
export function svg(tag, attributes = {}, children = []) {
  const node = document.createElementNS(SVG, tag);
  for (const [name, value] of Object.entries(attributes)) {
    if (value !== undefined && value !== null && value !== false) node.setAttribute(name, String(value));
  }
  for (const child of children) if (child) node.append(child);
  return node;
}

/** The recent values of one number, oldest first (at most `size`). */
export class History {
  /** @param {number} [size] */
  constructor(size = 90) {
    this.size = size;
    /** @type {(number | null)[]} */
    this.values = [];
  }

  /** @param {any} value */
  push(value) {
    this.values.push(known(value) ? value : null);
    if (this.values.length > this.size) this.values.splice(0, this.values.length - this.size);
  }

  /** The values measured (no gap), for the scale. */
  measured() {
    return /** @type {number[]} */ (this.values.filter((value) => value !== null));
  }
}

// ---------------------------------------------------------------- sparkline

/**
 * A line of the recent values over a light wash; gaps (nothing measured) break the line.
 * @param {{label: string, width?: number, height?: number, floor?: number}} options
 */
export function sparkline({ label, width = 240, height = 56, floor = 0 }) {
  const area = svg("path", { class: "metrics-spark-area" });
  const line = svg("path", { class: "metrics-spark-line" });
  const dot = svg("circle", { class: "metrics-spark-dot", r: 3.5, cx: -10, cy: -10 });
  const node = svg("svg", { class: "metrics-spark", viewBox: `0 0 ${width} ${height}`, preserveAspectRatio: "none",
    role: "img", "aria-label": label }, [area, line, dot]);

  /** @param {(number | null)[]} values @param {{max?: number, describe?: (last: any, top: number) => string}} [o] */
  function update(values, { max, describe } = {}) {
    const measured = /** @type {number[]} */ (values.filter((value) => value !== null));
    const top = Math.max(max ?? 0, ...measured, floor + 1e-9);
    const step = values.length > 1 ? width / (values.length - 1) : width;
    const y = (/** @type {number} */ value) => height - 3 - ((value - floor) / (top - floor)) * (height - 8);
    let path = "";
    let fill = "";
    let run = [];
    const flush = () => {
      if (run.length === 1) path += "l0.1,0 ";        // a measure alone between gaps: a dot (round caps), not nothing
      if (run.length) {
        const [first] = run;
        const last = run[run.length - 1];
        fill += `M${first[0]},${height} ${run.map(([x, v]) => `L${x},${v}`).join(" ")} L${last[0]},${height} Z `;
      }
      run = [];
    };
    values.forEach((value, index) => {
      if (value === null) { flush(); return; }
      const x = Math.round(index * step * 10) / 10;
      const yv = Math.round(y(value) * 10) / 10;
      path += `${run.length ? "L" : "M"}${x},${yv} `;
      run.push([x, yv]);
    });
    flush();
    line.setAttribute("d", path.trim() || `M0,${height - 3} L${width},${height - 3}`);
    area.setAttribute("d", fill.trim());
    const lastIndex = values.length - 1;
    const last = values[lastIndex];
    dot.setAttribute("cx", String(last === null || last === undefined ? -10 : Math.round(lastIndex * step)));
    dot.setAttribute("cy", String(last === null || last === undefined ? -10 : Math.round(y(last))));
    node.setAttribute("aria-label", describe ? `${label}: ${describe(last, top)}` : label);
  }
  update([]);
  return { node, update };
}

// ---------------------------------------------------------------- ring

/** A ring filled to a share 0..1. @param {{size?: number}} [options] */
export function ring({ size = 64 } = {}) {
  const radius = size / 2 - 5;
  const around = 2 * Math.PI * radius;
  const track = svg("circle", { class: "metrics-ring-track", cx: size / 2, cy: size / 2, r: radius });
  const arc = svg("circle", { class: "metrics-ring-arc", cx: size / 2, cy: size / 2, r: radius,
    "stroke-dasharray": `0 ${around}`, transform: `rotate(-90 ${size / 2} ${size / 2})` });
  const node = svg("svg", { class: "metrics-ring", viewBox: `0 0 ${size} ${size}`, width: size, height: size,
    "aria-hidden": "true" }, [track, arc]);

  /** @param {any} share @param {string} state */
  function update(share, state) {
    const filled = known(share) ? Math.max(0, Math.min(1, share)) * around : 0;
    arc.setAttribute("stroke-dasharray", `${filled.toFixed(1)} ${around.toFixed(1)}`);
    node.setAttribute("class", `metrics-ring state-${state || "none"}`);
  }
  return { node, update };
}

// ---------------------------------------------------------------- meter

/** A bar filled to a share 0..1, read by screen readers as a meter. @param {string} label */
export function meter(label) {
  const fill = el("span.metrics-meter-fill");
  const node = el("span.metrics-meter", { role: "meter", "aria-label": label, "aria-valuemin": "0",
    "aria-valuemax": "100" }, [fill]);

  /** @param {any} share @param {string} state @param {string} [text] */
  function update(share, state, text) {
    const known_ = known(share);
    const percent = known_ ? Math.max(0, Math.min(100, share * 100)) : 0;
    fill.style.width = `${percent.toFixed(1)}%`;
    node.className = `metrics-meter state-${state || "none"}${known_ ? "" : " unknown"}`;
    if (known_) node.setAttribute("aria-valuenow", percent.toFixed(0));
    else node.removeAttribute("aria-valuenow");
    node.setAttribute("aria-valuetext", text || (known_ ? `${percent.toFixed(0)}%` : t("unknown")));
  }
  update(null, "none");
  return { node, update };
}

// ---------------------------------------------------------------- histogram

/**
 * A latency histogram: one bar per bucket that matters (the empty ones at both ends left out), p50 and p90 marked.
 * show(seconds) writes a bound. The bars show their bucket on hover; the hidden table lists every bucket.
 * @param {{label: string, show: (seconds: any) => string}} options
 */
export function histogram({ label, show }) {
  const width = 300;
  const height = 92;
  const bars = svg("g", { class: "metrics-hist-bars" });
  const marks = svg("g", { class: "metrics-hist-marks" });
  const plot = svg("svg", { class: "metrics-hist-plot", viewBox: `0 0 ${width} ${height}`,
    preserveAspectRatio: "none", "aria-hidden": "true" }, [svg("line", { class: "metrics-hist-base", x1: 0,
    x2: width, y1: height - 0.5, y2: height - 0.5 }), bars, marks]);
  const axis = el("div.metrics-hist-axis");
  const table = el("table.visually-hidden");
  const empty = el("p.metrics-hist-empty", { text: t("No call measured yet") });
  const node = el("figure.metrics-hist", {}, [plot, axis, empty, table]);
  let shape = "";

  /** @param {any} view {bounds, counts, count, p50, p90, p99} */
  function update(view) {
    const counts = view?.counts || [];
    const bounds = view?.bounds || [];
    const used = counts.map((/** @type {number} */ c, /** @type {number} */ i) => (c ? i : -1))
      .filter((/** @type {number} */ i) => i >= 0);
    empty.hidden = Boolean(used.length);
    plot.style.visibility = used.length ? "" : "hidden";
    if (!used.length) { axis.replaceChildren(); table.replaceChildren(); shape = ""; return; }
    const from = Math.max(0, used[0] - 1);
    const to = Math.min(counts.length - 1, used[used.length - 1] + 1);
    const slots = to - from + 1;
    const gap = 2;
    const barWidth = Math.max(2, (width - gap * (slots - 1)) / slots);
    const top = Math.max(...counts.slice(from, to + 1));
    const range = (/** @type {number} */ index) => {
      const low = index ? show(bounds[index - 1]) : "0";
      return index < bounds.length ? `${low} – ${show(bounds[index])}` : `> ${show(bounds[bounds.length - 1])}`;
    };
    if (shape !== `${from}:${to}`) {                       // a new range of buckets: new bars, else updated in place
      shape = `${from}:${to}`;
      bars.replaceChildren(...Array.from({ length: slots }, (_, slot) => svg("g", { class: "metrics-hist-bar" }, [
        svg("rect", { class: "metrics-hist-hit", x: slot * (barWidth + gap), y: 0, width: barWidth + gap,
          height }),
        svg("path", { class: "metrics-hist-fill" })])));
      axis.replaceChildren(el("span", { text: from ? show(bounds[from - 1]) : "0" }),
        el("span", { text: to < bounds.length ? show(bounds[to]) : `> ${show(bounds[bounds.length - 1])}` }));
    }
    Array.from(bars.children).forEach((group, slot) => {
      const index = from + slot;
      const hits = counts[index] || 0;
      const tall = hits ? Math.max(3, (hits / top) * (height - 6)) : 0;
      const x = slot * (barWidth + gap);
      const r = Math.min(4, barWidth / 2, tall);
      const y = height - tall;
      group.lastElementChild?.setAttribute("d", tall ? `M${x},${height} V${y + r} Q${x},${y} ${x + r},${y} ` +
        `H${x + barWidth - r} Q${x + barWidth},${y} ${x + barWidth},${y + r} V${height} Z` : "");
      group.firstElementChild?.setAttribute("data-tip", t("{range} · calls: {count}", { range: range(index),
        count: hits }));
    });
    const at = (/** @type {any} */ seconds) => {
      for (let index = from; index <= to; index += 1) {
        const high = index < bounds.length ? bounds[index] : Infinity;
        if (seconds <= high) {
          const low = index ? bounds[index - 1] : 0;
          const inside = Number.isFinite(high) && high > low ? (seconds - low) / (high - low) : 0.5;
          return (index - from + Math.max(0, Math.min(1, inside))) * (barWidth + gap) - gap / 2;
        }
      }
      return width;
    };
    marks.replaceChildren(...[["p50", view.p50], ["p90", view.p90]].filter(([, value]) => known(value))
      .map(([name, value]) => svg("g", { class: `metrics-hist-mark ${name}` }, [
        svg("line", { x1: at(value), x2: at(value), y1: 0, y2: height }),
        svg("text", { x: Math.min(width - 22, at(value) + 3), y: 10 }, [document.createTextNode(String(name))])])));
    table.replaceChildren(el("caption", { text: label }), el("tr", {}, [el("th", { text: t("Range") }),
      el("th", { text: t("Calls") })]), ...counts.map((/** @type {number} */ hits, /** @type {number} */ i) => (hits
      ? el("tr", {}, [el("td", { text: range(i) }), el("td", { text: String(hits) })]) : null)).filter(Boolean));
  }
  return { node, update };
}

// ---------------------------------------------------------------- one call's time

/** The parts of a call, in order (key, label, class). */
export const WATERFALL_PARTS = [["queue_ms", mark("Waiting for the GPU"), "queue"],
  ["load_ms", mark("Loading the model"), "load"], ["prompt_ms", mark("Reading the prompt"), "prompt"],
  ["decode_ms", mark("Writing"), "decode"]];

/**
 * One call's time as a stacked bar: what it waited for, how long its engine read and wrote. A part the engine did
 * not report is left out (said in the legend), never guessed.
 * @param {any} record @param {(ms: any) => string} duration
 */
export function waterfall(record, duration) {
  const parts = WATERFALL_PARTS.map(([key, name, kind]) => ({ key, name: t(name), kind, ms: record?.[key] }));
  const shown = parts.filter((part) => known(part.ms) && part.ms > 0);
  const total = shown.reduce((sum, part) => sum + part.ms, 0);
  const bar = el("div.metrics-waterfall-bar", { role: "img", "aria-label": shown.map((part) =>
    `${part.name} ${duration(part.ms)}`).join(", ") || t("No timing reported") },
  shown.map((part) => el(`span.metrics-waterfall-part.${part.kind}`, {
    style: `flex-grow: ${Math.max(part.ms / (total || 1), 0.012).toFixed(4)}`,
    "data-tip": `${part.name}: ${duration(part.ms)}` })));
  const legend = el("ul.metrics-waterfall-legend", {}, parts.map((part) => el(`li.${part.kind}`, {}, [
    el("span.metrics-swatch", { "aria-hidden": "true" }), `${part.name}: `,
    el("strong", { text: known(part.ms) ? duration(part.ms) : t("not reported") })])));
  return el("div.metrics-waterfall", {}, [bar, legend]);
}

// ---------------------------------------------------------------- MoE layers

const ON_GPU = mark("Layer {layer}: experts on the GPU ({size})");
const IN_RAM = mark("Layer {layer}: experts in RAM ({size})");

/**
 * A MoE model's layers in one strip: filled = experts on the GPU, hatched = in RAM (the texture, not only the colour,
 * tells them apart). @param {any[]} layers @param {(mb: any) => string} megabytes
 */
export function layerStrip(layers, megabytes) {
  const gpu = layers.filter((row) => row.where === "gpu").length;
  const label = t("Layers with their experts on the GPU: {gpu}; in RAM: {ram}", { gpu, ram: layers.length - gpu });
  return el("div.metrics-layers", { role: "img", "aria-label": label }, layers.map((row) => el(
    `span.metrics-layer.${row.where === "gpu" ? "gpu" : "ram"}`, { "data-tip": t(row.where === "gpu" ? ON_GPU
      : IN_RAM, { layer: row.layer, size: megabytes(row.expert_mb) }) })));
}

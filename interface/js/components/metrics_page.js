// @ts-check
/**
 * The live metrics page (More > System > Live metrics; the address #/metrics): everything the engine measures about
 * its model calls and the machine, live, in place of the chat. Owner only. Its modules, its stylesheet
 * (css/metrics_page.css) and its translations (i18n/pages/metrics) load when it first opens.
 *
 *   Now                 live speed, time to first token, drafting acceptance, GPU (large, first), then the pulse
 *   Speed and latency   metrics_view.js buildSpeed: percentiles, TTFT / ITL / end-to-end histograms, the engines
 *   Requests            metrics_requests.js: running now, the newest calls with their drill-down
 *   Cache and drafting  metrics_sections.js buildCache: prompt cache, KV cache per slot, drafters
 *   Machine             metrics_sections.js buildMachine: GPUs, who holds them, resident models, CPU, RAM, processes
 *   Engines             metrics_engines.js: Ollama, llama-server (with its MoE placement), colibrì, vLLM, Strata
 *
 * Updates: one GET /api/system/metrics-live every 1, 2 (the default) or 5 seconds while the page is shown; none while
 * it is hidden, paused or closed. Every number explains itself in plain words on hover and on keyboard focus (one
 * tooltip, role="tooltip"); the legend says what the state colours and shapes mean and where their limits are.
 */

import { t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { appState } from "../state/app_state.js";
import { el } from "../utils/dom.js";
import { scrollBehavior } from "../utils/motion.js";
import { History } from "./metrics_charts.js";
import { buildEngines } from "./metrics_engines.js";
import { RULES, STATE_ICONS, STATE_NAMES, clock } from "./metrics_format.js";
import { buildRequests } from "./metrics_requests.js";
import { buildCache, buildMachine } from "./metrics_sections.js";
import { buildNow, buildSpeed } from "./metrics_view.js";

export const PAGE_ID = "metrics-page";
export const OPEN_CLASS = "metrics-page-open";
export const PAGE_HASH = /^#\/metrics\/?$/;
const STYLE_ID = "metrics-page-style";
export const ENDPOINT = "/api/system/metrics-live?requests=50";
export const INTERVALS = [1, 2, 5];
const INTERVAL_KEY = "carlegid.metrics.interval";
const LEAVING = "#new-chat, .conversation-title, #open-artifacts, #open-training, #open-model-arena, #open-data-builder, #open-gallery, #open-media-studio, #open-media-audio, #open-media-translate, #open-media-video, #open-model-hub, #open-cache-cleanup, #open-team-channels, #open-api-monitor, #open-live-checks";

let active = null;
let watchingChats = false;

function loadStyle() {
  if (document.getElementById(STYLE_ID)) return Promise.resolve();
  return new Promise((resolve) => {
    document.head.append(el("link", { id: STYLE_ID, rel: "stylesheet", href: "css/metrics_page.css", onload: resolve,
      onerror: resolve }));
  });
}

function container() {
  const found = document.getElementById(PAGE_ID);
  if (found) return found;
  const made = el(`section.metrics-page#${PAGE_ID}`, { "aria-label": t("Live metrics") });
  (document.querySelector?.(".main") || document.body).append(made);
  return made;
}

function savedInterval() {
  try {
    const value = Number(localStorage.getItem(INTERVAL_KEY));
    return INTERVALS.includes(value) ? value : 2;
  } catch (_) {
    return 2;
  }
}

/** The legend: what the states mean, and their limits. */
function legend() {
  const names = { speed: t("Live speed"), ttft: t("Time to first token"), itl: t("Between tokens"),
    queue: t("Waiting for the GPU"), acceptance: t("Drafting acceptance"), cache: t("Prompt cache hits"),
    success: t("Success"), vram: t("VRAM"), kv: t("KV cache in use"), ram: t("Memory"),
    temperature: t("Temperature"), experts: t("Experts in VRAM") };
  return el("div.metrics-legend", { id: "metrics-legend", hidden: true }, [
    el("ul.metrics-legend-states", {}, ["ok", "watch", "bad", "none"].map((state) => el(`li.state-${state}`, {}, [
      el("span.metrics-badge-icon", { "aria-hidden": "true", text: STATE_ICONS[state] }),
      el("strong", { text: t(STATE_NAMES[state]) }), " ",
      state === "ok" ? t("within the good limit") : state === "watch" ? t("worth a look")
        : state === "bad" ? t("needs attention") : t("not judged: nothing measured, or nothing to judge")]))),
    el("table.metrics-legend-limits", {}, [el("caption", { text: t("The limits") }),
      el("tr", {}, [el("th", { text: t("Number") }), el("th", { text: t("Good") }), el("th", { text: t("Bad") })]),
      ...Object.entries(RULES).map(([name, rule]) => el("tr", {}, [el("td", { text: names[name] || name }),
        el("td", { text: `${rule.higher ? "≥" : "≤"} ${rule.show(rule.ok)}` }),
        el("td", { text: `${rule.higher ? "<" : ">"} ${rule.show(rule.watch)}` })]))]),
    el("p.metrics-note", { text: t("Point at a number, or move to it with Tab, to read what it means.") })]);
}

/** The one tooltip of the page: the explanation of the number under the pointer or the keyboard focus. */
function tooltips(root) {
  const tip = el("div.metrics-tip", { id: "metrics-tip", role: "tooltip", hidden: true });
  let anchor = null;
  const hide = () => { anchor = null; tip.hidden = true; };
  const show = (/** @type {Element | null} */ target) => {
    const owner = target?.closest?.("[data-tip]");
    if (!owner || !root.contains(owner)) { if (anchor) hide(); return; }
    const text = owner.getAttribute("data-tip") || "";
    if (!text) { hide(); return; }
    anchor = owner;
    tip.textContent = text;
    tip.hidden = false;
    const box = owner.getBoundingClientRect?.();
    if (!box) return;
    const width = Math.min(320, (globalThis.innerWidth || 800) - 16);
    tip.style.maxWidth = `${width}px`;
    const left = Math.max(8, Math.min(box.left, (globalThis.innerWidth || 800) - width - 8));
    const below = box.bottom + 8;
    const tall = tip.offsetHeight || 60;
    const top = below + tall > (globalThis.innerHeight || 600) ? Math.max(8, box.top - tall - 8) : below;
    tip.style.left = `${Math.round(left)}px`;
    tip.style.top = `${Math.round(top)}px`;
  };
  const listeners = [
    ["pointerover", (/** @type {any} */ event) => show(event.target)],
    ["pointerleave", hide],
    ["focusin", (/** @type {any} */ event) => show(event.target)],
    ["focusout", hide],
    ["keydown", (/** @type {any} */ event) => { if (event.key === "Escape" && anchor) hide(); }],
    ["scroll", hide],
  ];
  for (const [name, handler] of listeners) root.addEventListener(name, handler, name === "scroll");
  return { node: tip, hide };
}

export function closeMetricsPage() {
  active?.close();
}

/**
 * Opens the page (or keeps the one open). fetchSnapshot: how a snapshot is read (tests pass their own).
 * @param {any} client @param {{onClose?: () => void, fetchSnapshot?: (client: any) => Promise<any>}} [options]
 */
export async function openMetricsPage(client, { onClose, fetchSnapshot = (c) => c.request(ENDPOINT) } = {}) {
  if (active) return active;
  const root = container();
  const page = { close: () => {}, refresh: async () => {} };
  active = page;
  await Promise.all([loadStyle(), loadPageCatalog("metrics")]);
  const view = { interval: savedInterval(), paused: false };
  /** @type {Map<string, History>} */
  const histories = new Map();
  const context = { history: (/** @type {string} */ name) => {
    if (!histories.has(name)) histories.set(name, new History(90));
    return /** @type {History} */ (histories.get(name));
  } };
  const now = buildNow();
  const sections = [now, buildSpeed(), buildRequests(), buildCache(), buildMachine(), buildEngines()];
  let timer = null;
  let reading = false;

  // ---------------------------------------------------------------- header
  const state = el("span.metrics-state", { role: "status" });
  const updated = el("span.metrics-updated");
  const setState = (/** @type {string} */ kind, /** @type {string} */ text) => {
    state.className = `metrics-state ${kind}`;
    if (state.textContent !== text) state.textContent = text;
  };
  const every = el("select.metrics-select", { "aria-label": t("Refresh every"), onchange: () => {
    view.interval = Number(every.value) || 2;
    try { localStorage.setItem(INTERVAL_KEY, String(view.interval)); } catch (_) { /* private mode */ }
    schedule(0);
  } }, INTERVALS.map((seconds) => el("option", { value: String(seconds), text: t("every {seconds} s", { seconds }),
    selected: seconds === view.interval })));
  const pause = el("button.button.metrics-button", { type: "button", "aria-pressed": "false", text: t("Pause"),
    onclick: () => {
      view.paused = !view.paused;
      pause.textContent = view.paused ? t("Resume") : t("Pause");
      pause.setAttribute("aria-pressed", String(view.paused));
      if (view.paused) { stop(); setState("paused", t("Paused")); } else schedule(0);
    } });
  const legendBox = legend();
  const legendButton = el("button.button.metrics-button", { type: "button", "aria-expanded": "false",
    "aria-controls": "metrics-legend", text: t("Legend"), onclick: () => {
      legendBox.hidden = !legendBox.hidden;
      legendButton.setAttribute("aria-expanded", String(!legendBox.hidden));
    } });
  const jumps = [["metrics-now", t("Now")], ["metrics-speed", t("Speed and latency")], ["metrics-requests",
    t("Requests")], ["metrics-cache", t("Cache and drafting")], ["metrics-machine", t("Machine")],
  ["metrics-engines", t("Engines")]].map(([id, label]) => el("button.metrics-jump", { type: "button", text: label,
    onclick: () => document.getElementById(id)?.scrollIntoView({ behavior: scrollBehavior(), block: "start" }) }));
  const tip = tooltips(root);
  const loading = el("p.metrics-loading", { text: t("Reading the engine…") });

  root.replaceChildren(el("div.metrics-inner", {}, [
    el("header.metrics-header", {}, [
      el("button.metrics-sidebar-button", { type: "button", title: t("Open sidebar"), "aria-label": t("Open sidebar"),
        onclick: () => document.getElementById("sidebar-open")?.click(), text: "≡" }),
      el("h1.metrics-title", { text: t("Live metrics") }), state, updated,
      el("div.metrics-controls", {}, [every, pause, legendButton])]),
    legendBox,
    el("nav.metrics-jumps", { "aria-label": t("Groups of the page") }, jumps),
    loading, ...sections.map((part) => part.node), tip.node]));
  for (const part of sections) part.node.hidden = true;

  // ---------------------------------------------------------------- updates
  function render(snap) {
    loading.hidden = true;
    for (const part of sections) {
      part.node.hidden = false;
      try { part.update(snap, context); } catch (error) { console.warn("Live metrics: a group failed", error); }
    }
    updated.textContent = t("updated {time}", { time: clock(snap.time) });
  }
  async function refresh() {
    if (reading || active !== page) return;
    reading = true;
    try {
      const snap = await fetchSnapshot(client);
      if (active !== page) return;
      render(snap);
      if (!view.paused) setState("live", t("Live"));
    } catch (error) {
      if (active !== page) return;
      setState("stopped", t("Not updating: {error}", { error: error?.message || "" }));
    } finally {
      reading = false;
    }
  }
  function stop() {
    clearTimeout(timer);
    timer = null;
  }
  /** @param {number} [delay] */
  function schedule(delay = view.interval * 1000) {
    stop();
    if (view.paused || document.hidden || active !== page) return;
    timer = setTimeout(async () => {
      timer = null;
      await refresh();
      schedule();
    }, delay);
  }
  page.refresh = refresh;
  const onVisibility = () => { if (document.hidden) stop(); else schedule(0); };
  const onClick = (event) => { if (event.target?.closest?.(LEAVING)) page.close(); };
  const onHash = () => { if (!PAGE_HASH.test(location.hash)) page.close(); };
  page.close = () => {
    if (active !== page) return;
    active = null;
    stop();
    tip.hide();
    document.removeEventListener("visibilitychange", onVisibility);
    document.removeEventListener("click", onClick, true);
    window.removeEventListener("hashchange", onHash);
    document.body.classList.remove(OPEN_CLASS);
    root.hidden = true;
    root.replaceChildren();
    onClose?.();
  };
  if (!watchingChats) {
    watchingChats = true;
    appState.on("currentConversationId", () => active?.close());
  }
  document.addEventListener("visibilitychange", onVisibility);
  document.addEventListener("click", onClick, true);
  window.addEventListener("hashchange", onHash);
  root.hidden = false;
  document.body.classList.add(OPEN_CLASS);
  setState("", t("Connecting…"));
  await refresh();
  schedule();
  return page;
}

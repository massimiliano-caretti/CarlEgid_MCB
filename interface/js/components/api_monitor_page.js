// @ts-check
/**
 * The API monitor page (UNS-21; the address #/api-monitor): what CarlEgid's OpenAI-compatible /v1 endpoints served
 * since the engine started, a full view in place of the chat like the Training page. Owner only. Its module, its
 * stylesheet (css/api_monitor_page.css) and its translations (i18n/pages/api_monitor) load when it first opens.
 *
 *   summary         kept / size / since the start (or why the monitor is off); live or paused
 *   By endpoint     api_monitor_view.js groupTable: the kept window (p50 / p95) or since the start (means)
 *   Recent          api_monitor_view.js recordTable, filtered by endpoint and errors only
 *
 * Updates: one GET /api/api-monitor when it opens, then the engine's stream GET /api/api-monitor/stream (Server-Sent
 * Events, at most one snapshot a second, only after new requests): no polling. The stream is closed while the page
 * is hidden or paused, and when it closes; "Reconnect" opens it again after a failure.
 */

import { t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { appState } from "../state/app_state.js";
import { el } from "../utils/dom.js";
import "../utils/sse_stream.js";
import { endpointsOf, groupTable, recordTable, summaryLine } from "./api_monitor_view.js";
import { showToast } from "./toast.js";

export const PAGE_ID = "api-monitor-page";
export const OPEN_CLASS = "api-monitor-page-open";
export const PAGE_HASH = /^#\/api-monitor\/?$/;
const STYLE_ID = "api-monitor-page-style";
const SNAPSHOT = "/api/api-monitor?limit=200";
const STREAM = "/api/api-monitor/stream";
const LEAVING = "#new-chat, .conversation-title, #open-artifacts, #open-training, #open-model-arena, #open-data-builder, #open-gallery, #open-media-studio, #open-media-audio, #open-media-translate, #open-media-video, #open-model-hub, #open-cache-cleanup, #open-team-channels, #open-metrics, #open-live-checks";

let active = null;
let watchingChats = false;

function loadStyle() {
  if (document.getElementById(STYLE_ID)) return Promise.resolve();
  return new Promise((resolve) => {
    document.head.append(el("link", { id: STYLE_ID, rel: "stylesheet", href: "css/api_monitor_page.css", onload: resolve, onerror: resolve }));
  });
}

function container() {
  const found = document.getElementById(PAGE_ID);
  if (found) return found;
  const made = el(`section.api-monitor-page#${PAGE_ID}`, { "aria-label": t("API monitor") });
  (document.querySelector?.(".main") || document.body).append(made);
  return made;
}

/** Reads the engine's stream until it ends or `signal` aborts; onSnapshot for every snapshot event. */
export async function followStream(client, onSnapshot, signal) {
  const response = await fetch(client.url(STREAM), { headers: client.authHeaders(), signal, cache: "no-store" });
  if (!response.ok || !response.body) throw new Error(response.statusText || String(response.status));
  await globalThis.CarlEgidSse.readStream(response.body, (message) => {
    if (message.data) onSnapshot(JSON.parse(message.data));
  });
}

export function closeApiMonitorPage() {
  active?.close();
}

/**
 * Opens the page (or keeps the one open). follow: the stream reader (tests pass their own).
 * @param {any} client @param {{onClose?: () => void, follow?: typeof followStream}} [options]
 */
export async function openApiMonitorPage(client, { onClose, follow = followStream } = {}) {
  if (active) return active;
  const root = container();
  const page = { close: () => {} };
  active = page;
  await Promise.all([loadStyle(), loadPageCatalog("api_monitor")]);
  let snapshot;
  try { snapshot = await client.request(SNAPSHOT); } catch (error) {
    active = null;
    showToast(error.message, { error: true });
    return null;
  }
  const view = { lifetime: false, endpoint: "", errorsOnly: false, paused: false };
  let reader = null;            // the AbortController of the open stream
  const summary = el("p.api-monitor-summary");
  const state = el("span.api-monitor-state");
  const groups = el("div.api-monitor-groups-box");
  const recent = el("div.api-monitor-records-box");
  const endpoints = el("select.api-monitor-select", { "aria-label": t("Endpoint"),
    onchange: () => { view.endpoint = endpoints.value; render(); } });

  function render() {
    summary.textContent = summaryLine(snapshot);
    groups.replaceChildren(groupTable(view.lifetime ? snapshot.lifetime : snapshot.window, view.lifetime));
    const known = endpointsOf(snapshot);
    if (view.endpoint && !known.includes(view.endpoint)) known.push(view.endpoint);
    endpoints.replaceChildren(el("option", { value: "", text: t("All endpoints") }),
      ...known.map((name) => el("option", { value: name, text: name, selected: name === view.endpoint })));
    endpoints.value = view.endpoint;
    recent.replaceChildren(recordTable(snapshot.records, view));
  }

  // ---------------------------------------------------------------- the live stream
  const reconnect = el("button.button.api-monitor-reconnect", { type: "button", text: t("Reconnect"), hidden: true,
    onclick: () => start() });
  const pause = el("button.button", { type: "button", text: t("Pause"), onclick: () => {
    view.paused = !view.paused;
    pause.textContent = view.paused ? t("Resume") : t("Pause");
    if (view.paused) stop(); else start();
  } });
  function stop() {
    reader?.abort();
    reader = null;
    state.textContent = t("Paused");
    state.className = "api-monitor-state";
  }
  function start() {
    if (reader || view.paused || document.hidden || active !== page || typeof fetch !== "function") return;
    const controller = new AbortController();
    reader = controller;
    reconnect.hidden = true;
    state.textContent = t("Live");
    state.className = "api-monitor-state live";
    follow(client, (next) => { snapshot = next; render(); }, controller.signal).catch((error) => {
      if (controller.signal.aborted || active !== page) return;
      state.textContent = t("Live updates stopped: {error}", { error: error.message || "" });
      state.className = "api-monitor-state stopped";
      reconnect.hidden = false;
    }).finally(() => { if (reader === controller) reader = null; });
  }
  const onVisibility = () => { if (document.hidden) { reader?.abort(); reader = null; } else start(); };

  // ---------------------------------------------------------------- the page
  const switchView = (lifetime) => () => { view.lifetime = lifetime; kept.classList.toggle("selected", !lifetime);
    sinceStart.classList.toggle("selected", lifetime); render(); };
  const kept = el("button.api-monitor-tab.selected", { type: "button", text: t("Kept requests"), onclick: switchView(false) });
  const sinceStart = el("button.api-monitor-tab", { type: "button", text: t("Since the start"), onclick: switchView(true) });
  const errorsOnly = el("label.api-monitor-check", {}, [
    el("input", { type: "checkbox", onchange: (event) => { view.errorsOnly = Boolean(event.target.checked); render(); } }),
    t("Errors only")]);
  const section = (title, ...children) => el("section.api-monitor-section", {}, [el("h2.api-monitor-section-title", { text: title }), ...children]);
  root.replaceChildren(el("div.api-monitor-inner", {}, [
    el("header.api-monitor-header", {}, [
      el("button.api-monitor-sidebar-button", { type: "button", title: t("Open sidebar"), "aria-label": t("Open sidebar"),
        onclick: () => document.getElementById("sidebar-open")?.click(), text: "≡" }),
      el("h1.api-monitor-title", { text: t("API monitor") }), state, pause, reconnect]),
    summary,
    el("p.api-monitor-note", { text: t("Only what each request was and how it went is kept, in memory: never the prompt or the answer.") }),
    section(t("By endpoint and model"), el("div.api-monitor-tabs", { role: "group" }, [kept, sinceStart]), groups),
    section(t("Recent requests"), el("div.api-monitor-filters", {}, [endpoints, errorsOnly]), recent),
  ]));
  render();

  const onClick = (event) => { if (event.target?.closest?.(LEAVING)) page.close(); };
  const onHash = () => { if (!PAGE_HASH.test(location.hash)) page.close(); };
  page.close = () => {
    if (active !== page) return;
    active = null;
    reader?.abort();
    reader = null;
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
  start();
  return page;
}

// @ts-check
/**
 * The Training page (UNS-1; the address #/training): LoRA / QLoRA fine-tuning without the chat, a full view in the
 * main area in place of the chat (the sidebar stays), like the artifacts page. Owner only. Its module, its stylesheet
 * (css/training_page.css) and its translations (i18n/pages/training) load when it first opens: nothing at start-up.
 *
 *   Type / Model / Dataset / Devices / Parameters   training_form.js (the YAML configuration there too); the type
 *                                  (UNS-28, training_kinds.js): LoRA, an embedding model, a voice (vision on hold);
 *                                  the devices (PC-5.2, training_devices.js): this GPU, all GPUs, several computers
 *   Plan                           "Check the plan": finetune_read plan, shown by training_runs.js planView
 *   Run                            Start (a confirmation first; queued while the GPU is busy), the queue, the runs
 *                                  newest first with stop / resume / details / their configuration / export
 *                                  (training_export.js: a checkpoint, the quantisation, the importance matrix) /
 *                                  the live charts (training_charts.js, FEAT-1: loss, speed, GPU; loaded on demand);
 *                                  "Compare runs" (training_compare.js, CA-7, loaded on demand): the recorded fields
 *                                  side by side, then "repeat with one change" loads a new configuration in the form
 *
 * PC-5.4 "Guided path" (training_guided.js, loaded at the first switch, #/training/guided?…): from my data to a model
 * in five steps on the same calls; the header's switch goes between it and "All settings" (this form), and "Open all
 * settings" there fills this form with the choices made.
 *
 * Following a run: GET /api/training/state every POLL_MS (at most about once a second), only while a run is active or
 * a queued one waits, and only while the page is visible (paused on document.hidden); no poll at all otherwise.
 */

import { t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { appState } from "../state/app_state.js";
import { el } from "../utils/dom.js";
import { confirmDialog } from "./dialog.js";
import { showToast } from "./toast.js";
import { needsPolling, trainingApi } from "./training_api.js";
import { trainingForm } from "./training_form.js";
import { openExport } from "./training_export.js";
import { gateApi, lockOf, openGate } from "./training_gate.js";
import { openLogs } from "./training_logs.js";
import { openDetails, planView, queueRows, runRows } from "./training_runs.js";

export const PAGE_ID = "training-page";
export const OPEN_CLASS = "training-page-open";
export const PAGE_HASH = /^#\/training(?:\/?|\/guided(?:\?[^#]*)?)$/;
const GUIDED_HASH = /^#\/training\/guided(?:\?[^#]*)?$/;
const STYLE_ID = "training-page-style";
const POLL_MS = 2000;
const LEAVING = "#new-chat, .conversation-title, #open-artifacts, #open-model-arena, #open-api-monitor, #open-data-builder, #open-gallery, #open-media-studio, #open-media-audio, #open-media-translate, #open-media-video, #open-model-hub, #open-cache-cleanup, #open-team-channels, #open-metrics, #open-live-checks";

let active = null;           // the page shown: {close}
let watchingChats = false;

/** The stylesheet, inserted once (resolves when it applies; a failure leaves the page unstyled, never broken). */
function loadStyle() {
  if (document.getElementById(STYLE_ID)) return Promise.resolve();
  return new Promise((resolve) => {
    const link = el("link", { id: STYLE_ID, rel: "stylesheet", href: "css/training_page.css", onload: resolve, onerror: resolve });
    document.head.append(link);
  });
}

function container() {
  const found = document.getElementById(PAGE_ID);
  if (found) return found;
  const made = el(`section.training-page#${PAGE_ID}`, { "aria-label": t("Training") });
  (document.querySelector?.(".main") || document.body).append(made);
  return made;
}

export function closeTrainingPage() {
  active?.close();
}

/**
 * Opens the page (or keeps the one open). pollMs: the follow interval (tests shorten it).
 * @param {any} client @param {{onClose?: () => void, pollMs?: number}} [options]
 */
export async function openTrainingPage(client, { onClose, pollMs = POLL_MS } = {}) {
  if (active) return active;
  const root = container();
  const page = { close: () => {} };
  active = page;
  await Promise.all([loadStyle(), loadPageCatalog("training")]);
  let catalog;
  try { catalog = await trainingApi.catalog(client); } catch (error) {
    active = null;
    showToast(error.message, { error: true });
    return null;
  }
  const planBox = el("div.training-plan-box", {}, [el("p.training-empty", { text: t("Check the plan before starting: memory, disk and time on this computer") })]);
  const runsBox = el("div.training-runs");
  const queueBox = el("div.training-queue");
  const stale = () => planBox.classList.add("stale");
  const form = trainingForm(client, catalog, stale);
  let state = null;
  let gates = null;          // PC-5.3: the evaluation gate's verdicts and the gate running (training_gate.js)
  let timer = null;
  let mode = GUIDED_HASH.test(location.hash) ? "guided" : "full";       // PC-5.4
  let guided = null;         // the guided view once loaded (training_guided.js)

  // ---------------------------------------------------------------- following the runs
  const schedule = () => {
    clearTimeout(timer);
    timer = null;
    if (active !== page || mode !== "full" || document.hidden) return;
    if (!(needsPolling(state) || gates?.job?.running)) return;
    timer = setTimeout(refresh, Math.max(pollMs, 1));
  };
  const refresh = async () => {
    try {
      [state, gates] = await Promise.all([trainingApi.state(client), gateApi.gates(client).catch(() => null)]);
    } catch (_) { schedule(); return; }
    runsBox.replaceChildren(...runRows(state.runs || [], actions, gates));
    queueBox.replaceChildren(...queueRows(state.queue || [], unqueue));
    queueBox.hidden = !(state.queue || []).length;
    schedule();
  };
  const onVisibility = () => {
    if (!document.hidden && mode === "full") refresh();
    else { clearTimeout(timer); timer = null; }
  };

  // ---------------------------------------------------------------- actions
  const failed = (error) => showToast(error.message, { error: true });
  const checkPlan = async () => {
    planBox.classList.remove("stale");
    planBox.replaceChildren(el("p.training-empty", { text: t("Planning...") }));
    try {
      const result = await trainingApi.plan(client, form.values());
      const other = result.kind && result.kind !== "lora";            // UNS-28: its view loads on first use
      planBox.replaceChildren(other ? (await import("./training_kind_results.js")).kindPlanView(result) : planView(result));
      if (!other) form.showPlan(result);                                // PC-5.2: the layout, beside the choice
    }
    catch (error) { planBox.replaceChildren(el("p.training-verdict.refused", { text: error.message })); }
  };
  const start = async () => {
    const args = form.values();
    if (!args.base_model || !args.data) { showToast(t("Choose the base model folder and the data folder"), { error: true }); return; }
    const busy = needsPolling(state);
    const ok = await confirmDialog(t("Start the fine-tuning run?"),
      busy ? t("A run is on the GPU: this one joins the queue and starts after it. It can take hours.")
        : t("It runs in the background under its supervisor (heat guard, time and energy caps) and can take hours."),
      busy ? t("Add to the queue") : t("Start"));
    if (!ok) return;
    try {
      const done = await trainingApi.start(client, args);
      showToast(done.queued ? t("Added to the queue") : t("Run started: {handle}", { handle: done.started?.handle || "" }));
    } catch (error) { failed(error); }
    refresh();
  };
  const actions = {
    stop: async (handle) => { try { await trainingApi.stop(client, handle); showToast(t("Stop asked: it saves a checkpoint first")); } catch (error) { failed(error); } refresh(); },
    resume: async (handle) => {
      if (!await confirmDialog(t("Resume the run?"), t("{handle} continues from its last checkpoint.", { handle }), t("Resume"))) return;
      try { await trainingApi.resume(client, handle); } catch (error) { failed(error); }
      refresh();
    },
    details: async (handle) => { try { openDetails(await trainingApi.status(client, handle)); } catch (error) { failed(error); } },
    useConfig: async (handle) => { try { form.fill((await trainingApi.runConfig(client, handle)).args); showToast(t("Configuration loaded")); } catch (error) { failed(error); } },
    exportRun: async (run) => (run.kind && run.kind !== "lora"
      ? (await import("./training_kind_results.js")).openKindExport(client, run)
      : openExport(client, run, { lock: lockOf(gates?.gates?.[run.handle]),
        onGate: () => openGate(client, run, refresh) })),
    gate: (run) => openGate(client, run, refresh),                     // PC-5.3
    logs: (handle) => openLogs(client, handle),
    charts: async (handle, active) => (await import("./training_charts.js")).openCharts(client, handle, active),
  };
  const compareRuns = async () => (await import("./training_compare.js")).openCompare(client, state?.runs || [], {   // CA-7
    onRepeat: (args) => form.fill(args) });
  const unqueue = async (id) => { try { await trainingApi.unqueue(client, id); } catch (error) { failed(error); } refresh(); };

  // ---------------------------------------------------------------- the page
  const section = (title, ...children) => el("section.training-section", {}, [el("h2.training-section-title", { text: title }), ...children]);
  const fullBox = el("div.training-full", {}, [
    form.element,
    section(t("Plan"), el("div.training-buttons", {}, [el("button.button", { type: "button", text: t("Check the plan"), onclick: checkPlan })]), planBox),
    section(t("Runs"), el("div.training-buttons", {}, [el("button.button.primary", { type: "button", text: t("Start"), onclick: start }),
      el("button.button", { type: "button", text: t("Compare runs"), onclick: compareRuns })]),
      queueBox, runsBox)]);
  const guidedBox = el("div.training-guided-box", { hidden: true });
  const switches = [["guided", t("Guided path")], ["full", t("All settings")]].map(([id, label]) =>
    el("button.training-mode-button", { type: "button", "data-mode": id, text: label,
      onclick: () => setMode(id, true) }));
  const address = (next) => history.replaceState(null, "", `${location.pathname}${location.search}${next}`);
  const setMode = async (wanted, byClick = false) => {                     // PC-5.4: the guided path or the form
    mode = wanted;
    for (const button of switches) {
      button.setAttribute("aria-pressed", String(button.getAttribute("data-mode") === mode));
    }
    fullBox.hidden = mode !== "full";
    guidedBox.hidden = mode !== "guided";
    if (mode === "full") {
      guided?.hide();
      if (byClick && GUIDED_HASH.test(location.hash)) address("#/training");
      refresh();
      return;
    }
    clearTimeout(timer);
    timer = null;
    if (byClick && !GUIDED_HASH.test(location.hash)) address("#/training/guided");
    if (!guided) {
      const { guidedView } = await import("./training_guided.js");
      if (active !== page) return;
      guided = guided || guidedView(client, catalog, { pollMs,
        onFull: (args) => { form.fill(args); setMode("full", true); } });
      if (!guided.element.parentNode) guidedBox.append(guided.element);
    }
    if (mode === "guided") guided.show();
  };
  root.replaceChildren(el("div.training-page-inner", {}, [
    el("header.training-page-header", {}, [
      el("button.training-sidebar-button", { type: "button", title: t("Open sidebar"), "aria-label": t("Open sidebar"),
        onclick: () => document.getElementById("sidebar-open")?.click(), text: "≡" }),
      el("h1.training-page-title", { text: t("Training") }),
      el("div.training-mode", { role: "group", "aria-label": t("How to train") }, switches)]),
    fullBox, guidedBox,
  ]));
  const onClick = (event) => { if (event.target?.closest?.(LEAVING)) page.close(); };
  const onHash = () => {
    if (!PAGE_HASH.test(location.hash)) page.close();
    else setMode(GUIDED_HASH.test(location.hash) ? "guided" : "full");
  };
  page.close = () => {
    if (active !== page) return;
    active = null;
    clearTimeout(timer);
    guided?.dispose();
    document.removeEventListener("visibilitychange", onVisibility);
    document.removeEventListener("click", onClick, true);
    window.removeEventListener("hashchange", onHash);
    document.body.classList.remove(OPEN_CLASS);
    root.hidden = true;
    root.replaceChildren();
    onClose?.();
  };
  if (!watchingChats) {                                   // another chat opened from anywhere closes the page
    watchingChats = true;
    appState.on("currentConversationId", () => active?.close());
  }
  document.addEventListener("visibilitychange", onVisibility);
  document.addEventListener("click", onClick, true);
  window.addEventListener("hashchange", onHash);
  root.hidden = false;
  document.body.classList.add(OPEN_CLASS);
  root.scrollTop = 0;
  await setMode(mode);
  return page;
}

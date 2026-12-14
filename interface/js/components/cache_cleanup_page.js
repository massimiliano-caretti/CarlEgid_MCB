// @ts-check
/**
 * The Cache cleanup page (UNS-25; the address #/cache-cleanup): what CarlEgid's own caches and regenerable data take
 * on the disk, and freeing what the owner ticks, into the Trash only. Owner only; a full view in place of the chat.
 * Its module, its stylesheet (css/cache_cleanup_page.css) and its translations (i18n/pages/cache_cleanup) load when it
 * first opens: nothing of it costs anything before.
 *
 *   the list     GET /api/cache-cleanup: every item by group (caches ticked; logs, results, training files and the
 *                helpers' folders only when the owner ticks them; models shown, never freeable) with the sizes this
 *                engine last measured, shown at once
 *   the sizes    GET /api/cache-cleanup/sizes (Server-Sent Events, one event per item, drawn at most every RENDER_MS):
 *                read-only, it waits while a chat turn runs; closed with the page
 *   freeing      POST /api/cache-cleanup/plan -> the confirmation lists every entry that would move, what stays in
 *                use and what is refused -> only "Move to the Trash" sends POST /api/cache-cleanup/free with the
 *                plan's one-time token. The space comes back when the Trash is emptied; until then all can be restored
 */

import { t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { appState } from "../state/app_state.js";
import { el } from "../utils/dom.js";
import "../utils/sse_stream.js";
import { formatBytes, groupTitle, GROUPS, itemRow, planList, selectable, totals } from "./cache_cleanup_view.js";
import { openDialog } from "./dialog.js";
import { showToast } from "./toast.js";

export const PAGE_ID = "cache-cleanup-page";
export const OPEN_CLASS = "cache-cleanup-page-open";
export const PAGE_HASH = /^#\/cache-cleanup\/?$/;
const STYLE_ID = "cache-cleanup-page-style";
const CATALOG = "/api/cache-cleanup";
const SIZES = "/api/cache-cleanup/sizes";
const RENDER_MS = 120;
const LEAVING = "#new-chat, .conversation-title, #open-artifacts, #open-training, #open-model-arena, #open-api-monitor, #open-data-builder, #open-gallery, #open-media-studio, #open-media-audio, #open-media-translate, #open-media-video, #open-model-hub, #open-team-channels, #open-metrics, #open-live-checks";

let active = null;
let watchingChats = false;

function loadStyle() {
  if (document.getElementById(STYLE_ID)) return Promise.resolve();
  return new Promise((resolve) => {
    document.head.append(el("link", { id: STYLE_ID, rel: "stylesheet", href: "css/cache_cleanup_page.css", onload: resolve, onerror: resolve }));
  });
}

function container() {
  const found = document.getElementById(PAGE_ID);
  if (found) return found;
  const made = el(`section.cache-cleanup-page#${PAGE_ID}`, { "aria-label": t("Cache cleanup") });
  (document.querySelector?.(".main") || document.body).append(made);
  return made;
}

/** Reads the sizes stream until it ends or `signal` aborts; onEvent for every event. */
export async function followSizes(client, onEvent, signal) {
  const response = await fetch(client.url(SIZES), { headers: client.authHeaders(), signal, cache: "no-store" });
  if (!response.ok || !response.body) throw new Error(response.statusText || String(response.status));
  await globalThis.CarlEgidSse.readStream(response.body, (message) => {
    if (message.data) onEvent(JSON.parse(message.data));
  });
}

/** The confirmation of a plan: resolves true only on "Move to the Trash". */
function confirmPlan(plan, byId, trashDays) {
  return new Promise((resolve) => {
    let answered = false;
    const dialog = /** @type {(options: any) => {close: () => void, body: any, footer: any}} */ (openDialog);
    const { close, body, footer } = dialog({ title: t("Move to the Trash?"), wide: true,
      onClose: () => { if (!answered) resolve(false); } });
    body.append(
      el("p", { text: plan.moves ? t("These entries move to the Trash. Nothing is deleted: each can be restored for {days} days, and the space comes back when the Trash is emptied.", { days: trashDays })
        : t("Nothing to move: everything chosen is in use, missing or refused.") }),
      planList(plan, byId));
    footer.append(
      el("button.button", { type: "button", text: t("Cancel"), onclick: () => close() }),
      el("button.button.danger", { type: "button", text: t("Move to the Trash"), disabled: !plan.moves,
        onclick: () => { answered = true; close(); resolve(true); } }));
  });
}

export function closeCacheCleanupPage() {
  active?.close();
}

/**
 * Opens the page (or keeps the one open). follow: the sizes reader; confirm: the plan's confirmation (tests).
 * @param {any} client
 * @param {{onClose?: () => void, follow?: typeof followSizes, confirm?: typeof confirmPlan}} [options]
 */
export async function openCacheCleanupPage(client, { onClose, follow = followSizes, confirm = confirmPlan } = {}) {
  if (active) return active;
  const root = container();
  const page = { close: () => {}, measure: () => {} };
  active = page;
  await Promise.all([loadStyle(), loadPageCatalog("cache_cleanup")]);
  let catalog;
  try { catalog = await client.request(CATALOG); } catch (error) {
    active = null;
    showToast(error.message, { error: true });
    return null;
  }
  const items = catalog.items;
  const byId = new Map(items.map((item) => [item.id, item]));
  const sizes = new Map(items.filter((item) => item.last).map((item) => [item.id, item.last]));
  const chosen = new Set(items.filter((item) => item.chosen && selectable(item)).map((item) => item.id));
  let reader = null;
  let timer = null;

  const state = el("span.cache-cleanup-state");
  const summary = el("p.cache-cleanup-summary");
  const groups = el("div.cache-cleanup-groups");
  const measureButton = el("button.button", { type: "button", text: t("Measure again"), onclick: () => measure() });
  const freeButton = el("button.button.danger", { type: "button", text: t("Move the chosen to the Trash..."),
    onclick: () => freeChosen() });

  function render() {
    timer = null;
    const sum = totals(items, sizes, chosen);
    summary.textContent = t("{all} can be freed, {picked} chosen", { all: formatBytes(sum.all), picked: formatBytes(sum.picked) });
    freeButton.disabled = !chosen.size || Boolean(catalog.busy);
    const toggle = (id, on) => { if (on) chosen.add(id); else chosen.delete(id); schedule(); };
    groups.replaceChildren(...GROUPS.filter((group) => items.some((item) => item.group === group)).map((group) => {
      const members = items.filter((item) => item.group === group);
      return el("section.cache-cleanup-section", {}, [
        el("h2.cache-cleanup-section-title", { text: groupTitle(group) }),
        el("ul.cache-cleanup-list", {}, members.map((item) => itemRow(item, sizes.get(item.id), chosen.has(item.id), toggle)))]);
    }));
  }
  const schedule = () => { timer ??= setTimeout(render, RENDER_MS); };

  // ---------------------------------------------------------------- the sizes
  function measure() {
    if (active !== page || typeof fetch !== "function") return;
    reader?.abort();
    const controller = new AbortController();
    reader = controller;
    measureButton.disabled = true;
    state.textContent = t("Measuring...");
    follow(client, (event) => {
      if (event.type === "size") sizes.set(event.id, event);
      else if (event.type === "waiting") state.textContent = t(event.reason);
      else if (event.type === "done") state.textContent = t("Measured in {ms} ms", { ms: Math.round(event.ms) });
      schedule();
    }, controller.signal).catch((error) => {
      if (!controller.signal.aborted && active === page) state.textContent = t("Measuring stopped: {error}", { error: error.message || "" });
    }).finally(() => {
      if (reader === controller) reader = null;
      measureButton.disabled = false;
    });
  }
  page.measure = measure;

  // ---------------------------------------------------------------- freeing
  async function freeChosen() {
    let plan;
    try {
      plan = await client.request(`${CATALOG}/plan`, { method: "POST", body: { items: [...chosen] } });
    } catch (error) { showToast(error.message, { error: true }); return; }
    if (!await confirm(plan, byId, catalog.trash_days)) return;
    let result;
    try {
      result = await client.request(`${CATALOG}/free`, { method: "POST", body: { token: plan.token } });
    } catch (error) { showToast(error.message, { error: true }); return; }
    showToast(t("Moved {size} to the Trash ({count} entries)", { size: formatBytes(result.bytes), count: result.moved.length }));
    if (result.failed.length) showToast(t("{count} entries were left where they are", { count: result.failed.length }), { error: true });
    if (result.stopped) showToast(t(result.stopped), { error: true });
    measure();
  }

  // ---------------------------------------------------------------- the page
  root.replaceChildren(el("div.cache-cleanup-inner", {}, [
    el("header.cache-cleanup-header", {}, [
      el("button.cache-cleanup-sidebar-button", { type: "button", title: t("Open sidebar"), "aria-label": t("Open sidebar"),
        onclick: () => document.getElementById("sidebar-open")?.click(), text: "≡" }),
      el("h1.cache-cleanup-title", { text: t("Cache cleanup") }), state]),
    summary,
    catalog.busy ? el("p.cache-cleanup-busy", { role: "status", text: t(catalog.busy) }) : null,
    el("p.cache-cleanup-note-line", { text: t("Nothing is deleted: what you free moves to the Trash, where it can be restored for {days} days. Your files, chats, memories and models are never listed.", { days: catalog.trash_days }) }),
    el("div.cache-cleanup-actions", {}, [freeButton, measureButton,
      el("button.button", { type: "button", text: t("Open the Trash"),
        onclick: () => document.dispatchEvent(new CustomEvent("carlegid:open-trash")) })]),
    groups]));
  render();

  const onClick = (event) => { if (event.target?.closest?.(LEAVING)) page.close(); };
  const onHash = () => { if (!PAGE_HASH.test(location.hash)) page.close(); };
  page.close = () => {
    if (active !== page) return;
    active = null;
    reader?.abort();
    reader = null;
    if (timer) clearTimeout(timer);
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
  document.addEventListener("click", onClick, true);
  window.addEventListener("hashchange", onHash);
  root.hidden = false;
  document.body.classList.add(OPEN_CLASS);
  measure();
  return page;
}

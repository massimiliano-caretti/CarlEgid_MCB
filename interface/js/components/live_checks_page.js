/**
 * The Live checks page (the address #/live-checks; More > System > Live checks and the command palette): the features
 * that are built and tested but still wait for a person to try them once in the real browser or with real models.
 * Each row says where to go, what to do and what you should see; the owner marks it works / does not work / skip,
 * with a note, and the developer reads the answers from the export. Owner only; a full view in place of the chat.
 * Its modules, its stylesheet (css/live_checks_page.css) and its translations (i18n/pages/live_checks) load when it
 * first opens: nothing of it costs anything before.
 *
 *   the list     GET /api/live-checks: config/live_checks.yaml, the answers, and the needs missing right now
 *                (Ollama, ComfyUI, the profile's features, a GPU, Podman / Docker; the microphone and the camera are
 *                looked for here): the rows that need them are greyed out with the reason, still answerable
 *   an answer    PUT /api/live-checks/{id} {state, note}: shown at once, put back with a notice if the engine refuses
 *   results      "Copy results" (the Markdown export) and the Markdown / JSON downloads (GET .../export)
 *   keys         ↑ ↓ or J K move between rows, 1 works, 2 does not work, 3 skip, 0 clears, N the note, O opens the
 *                place, / the search; the last row opened is focused again when the page comes back
 */

import { mark, t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { appState } from "../state/app_state.js";
import { copyToClipboard, downloadBlob, el } from "../utils/dom.js";
import { scrollBehavior } from "../utils/motion.js";
import {
  answeredText, counts, ENTRIES, FILTERS, fold, KEYS_TO_STATES, matches, missingNeeds, pick, placeName, progressBar,
  searchText, SETTINGS_CATALOGS, STATE_GLYPHS, STATE_LABELS, STATES, summaryText,
} from "./live_checks_view.js";
import { showToast } from "./toast.js";

export const PAGE_ID = "live-checks-page";
export const OPEN_CLASS = "live-checks-page-open";
export const PAGE_HASH = /^#\/live-checks\/?$/;
const STYLE_ID = "live-checks-page-style";
const ROUTE = "/api/live-checks";
const LAST_KEY = "carlegid.liveChecksLast";
const LEAVING = "#new-chat, .conversation-title, #open-artifacts, #open-training, #open-model-arena, #open-api-monitor, #open-data-builder, #open-gallery, #open-media-studio, #open-media-audio, #open-media-translate, #open-media-video, #open-model-hub, #open-cache-cleanup, #open-team-channels, #open-metrics";

let active = null;
let watchingChats = false;

function loadStyle() {
  if (document.getElementById(STYLE_ID)) return Promise.resolve();
  return new Promise((resolve) => {
    document.head.append(el("link", { id: STYLE_ID, rel: "stylesheet", href: "css/live_checks_page.css", onload: resolve, onerror: resolve }));
  });
}

function container() {
  const found = document.getElementById(PAGE_ID);
  if (found) return found;
  const made = el(`section.live-checks-page#${PAGE_ID}`, { "aria-label": t("Live checks") });
  (document.querySelector?.(".main") || document.body).append(made);
  return made;
}

/** The kinds of media devices this browser has (null when it cannot tell: no secure page, no API). */
async function deviceKinds() {
  try {
    const list = await navigator.mediaDevices?.enumerateDevices?.();
    return list ? new Set(list.map((device) => device.kind)) : null;
  } catch (_) { return null; }
}

/** The microphone and the camera, looked for in this browser: the engine cannot see them. */
export async function withDevices(needs, kinds = deviceKinds) {
  const found = await kinds();
  for (const need of Object.values(needs)) {
    if (!["audioinput", "videoinput"].includes(need.detect) || !found) continue;
    need.available = found.has(need.detect);
    need.reason = need.available ? "" : need.detect === "audioinput" ? mark("No microphone found in this browser")
      : mark("No camera found in this browser");
  }
  return needs;
}

/** Opens Settings with its search box filled with `text` (Settings > the section). */
async function openSettingsAt(text) {
  document.getElementById("open-settings")?.click();
  await new Promise((resolve) => requestAnimationFrame(() => resolve(null)));
  const box = [...document.querySelectorAll(".dialog .settings-filter")].pop();
  if (!box) return;
  box.value = text;
  box.dispatchEvent(new Event("input", { bubbles: true }));
}

/** Goes where an item's route says: a page's More entry, Settings searched, or the element clicked. */
export async function openRoute(route) {
  if (route.startsWith("settings:")) {
    const text = route.slice(9);
    if (SETTINGS_CATALOGS[text]) await loadPageCatalog(SETTINGS_CATALOGS[text]);
    await openSettingsAt(t(text));
  } else if (route.startsWith("click:")) {
    /** @type {HTMLElement|null} */ (document.querySelector(route.slice(6)))?.click();
  } else {
    const entry = ENTRIES[route] ? document.getElementById(ENTRIES[route]) : null;
    if (entry) entry.click(); else location.hash = route;
  }
}

/** Reads the export (Markdown or JSON) with the session's headers. */
export async function readExport(client, format) {
  const response = await fetch(client.url(`${ROUTE}/export?format=${format}`), { headers: client.authHeaders(), cache: "no-store" });
  if (!response.ok) throw new Error(response.statusText || String(response.status));
  return response;
}

export function closeLiveChecksPage() {
  active?.close();
}

/**
 * Opens the page (or keeps the one open). go: what "Open" does (tests); kinds: the device lookup (tests).
 * @param {any} client
 * @param {{onClose?: () => void, go?: (route: string) => any, kinds?: () => Promise<Set<string>|null>}} [options]
 */
export async function openLiveChecksPage(client, { onClose, go = openRoute, kinds = deviceKinds } = {}) {
  if (active) return active;
  const root = container();
  const page = { close: () => {}, rows: /** @type {any[]} */ ([]) };
  active = page;
  await Promise.all([loadStyle(), loadPageCatalog("live_checks")]);
  let data;
  try { data = await client.request(ROUTE); } catch (error) {
    active = null;
    showToast(error.message, { error: true });
    return null;
  }
  await withDevices(data.needs, kinds);
  let filter = "all";
  let words = /** @type {string[]} */ ([]);
  let current = null;                                      // the row the keys act on
  const announce = el("p.live-checks-sr", { "aria-live": "polite" });

  // ---------------------------------------------------------------- the rows
  function makeRow(item) {
    const row = { item, answer: data.answers[item.id] || null, missing: missingNeeds(item, data.needs), text: searchText(item) };
    const titleId = `live-check-${item.id.replace(/[^A-Za-z0-9_-]/g, "_")}`;
    const buttons = Object.fromEntries(STATES.map((state) => [state, el(`button.live-check-choice.${state}`, {
      type: "button", "aria-pressed": "false", onclick: () => answer(row, row.answer?.state === state ? "" : state),
    }, [el("span.live-check-glyph", { "aria-hidden": "true", text: STATE_GLYPHS[state] }), t(STATE_LABELS[state])])]));
    const note = el("input.live-check-note", { type: "text", maxlength: "2000", placeholder: t("Add a note (what you saw, what went wrong)"),
      "aria-label": t("Note on {title}", { title: pick(item.title) }), value: row.answer?.note || "" });
    note.addEventListener("change", () => answer(row, row.answer?.state || "", note.value));
    note.addEventListener("keydown", (event) => {
      if (event.key === "Enter") { event.preventDefault(); note.blur(); row.node.focus(); }
      if (event.key === "Escape") { event.stopPropagation(); note.value = row.answer?.note || ""; row.node.focus(); }
    });
    const when = el("span.live-check-when");
    const unavailable = el("p.live-check-unavailable", { role: "note" });
    const needs = el("span.live-check-needs");
    row.node = el("article.live-check", { tabindex: "0", "data-id": item.id, "aria-labelledby": titleId,
      onfocusin: () => { current = row; } }, [
      el("div.live-check-head", {}, [
        el("span.live-check-mark", { "aria-hidden": "true" }),
        el("div.live-check-heading", {}, [
          el(`h3.live-check-title#${titleId}`, { text: pick(item.title) }),
          el("p.live-check-meta", {}, [el("code.live-check-id", { text: item.id }), needs])]),
        el("div.live-check-choices", { role: "group", "aria-label": t("Result of {title}", { title: pick(item.title) }) },
          STATES.map((state) => buttons[state]))]),
      el("div.live-check-body", {}, [
        el("p.live-check-where", {}, [el("span.live-check-label", { text: t("Where") }),
          el("button.live-check-go", { type: "button", text: placeName(item.route), title: item.route,
            onclick: () => openItem(row) })]),
        el("ol.live-check-steps", {}, (pick(item.steps) || []).map((step) => el("li", { text: step }))),
        el("p.live-check-expected", {}, [el("span.live-check-label", { text: t("You should see") }), pick(item.expected)]),
        unavailable,
        el("div.live-check-note-row", {}, [note, when])])]);
    row.paint = () => {
      const state = row.answer?.state || "";
      row.node.className = `live-check${state ? ` ${state}` : ""}${row.missing.length ? " unavailable" : ""}`;
      for (const name of STATES) buttons[name].setAttribute("aria-pressed", String(state === name));
      row.node.querySelector(".live-check-mark").textContent = STATE_GLYPHS[state] || "";
      when.textContent = answeredText(row.answer);
      needs.replaceChildren(...(item.needs || []).map((name) => el(
        `span.live-check-need${data.needs[name]?.available === false ? ".missing" : ""}`, { text: pick(data.needs[name]?.label) || name })));
      unavailable.hidden = !row.missing.length;
      unavailable.textContent = row.missing.length ? t("Not available right now: {reasons}", {
        reasons: row.missing.map((need) => (need.reason ? `${need.label} (${need.reason})` : need.label)).join("; ") }) : "";
    };
    row.note = note;
    row.paint();
    return row;
  }
  page.rows = data.items.map(makeRow);
  const byArea = data.areas.map((area) => ({ area, rows: page.rows.filter((row) => row.item.area === area.id) }))
    .filter((group) => group.rows.length);

  // ---------------------------------------------------------------- the progress
  const overall = progressBar("overall");
  const summary = el("p.live-checks-summary");
  const filterButtons = FILTERS.map(([id, label]) => ({ id, count: el("span.live-checks-count"), node: null }));
  for (const button of filterButtons) {
    button.node = el("button.live-checks-filter", { type: "button", "data-filter": button.id,
      "aria-pressed": String(button.id === filter), onclick: () => { filter = button.id; refilter(); } }, [
      el("span", { text: t(FILTERS.find(([id]) => id === button.id)[1]) }), button.count]);
  }
  const sections = byArea.map(({ area, rows }) => {
    const bar = progressBar();
    const numbers = el("span.live-checks-area-count");
    const heading = el("h2.live-checks-area-title", { text: pick(area.title) });
    const node = el("section.live-checks-area", { "aria-label": pick(area.title) }, [
      el("div.live-checks-area-head", {}, [heading, numbers, bar.node]), ...rows.map((row) => row.node)]);
    return { rows, node, bar, numbers };
  });
  const empty = el("p.live-checks-empty", { hidden: true, text: t("No check matches.") });

  function refresh() {
    const sum = counts(page.rows);
    overall.update(sum);
    summary.textContent = summaryText(sum);
    const per = { all: sum.total, todo: sum.todo, fails: sum.fails, done: sum.done, unavailable: sum.unavailable };
    for (const button of filterButtons) button.count.textContent = String(per[button.id]);
    for (const section of sections) {
      const own = counts(section.rows);
      section.bar.update(own);
      section.numbers.textContent = t("{done} of {total}", { done: own.done, total: own.total });
    }
  }
  function refilter() {
    for (const button of filterButtons) button.node.setAttribute("aria-pressed", String(button.id === filter));
    let shown = 0;
    for (const section of sections) {
      let own = 0;
      for (const row of section.rows) { row.node.hidden = !matches(row, filter, words); own += row.node.hidden ? 0 : 1; }
      section.node.hidden = !own;
      shown += own;
    }
    empty.hidden = shown > 0;
  }

  // ---------------------------------------------------------------- answers
  async function answer(row, state, note = row.note.value) {
    const before = row.answer;
    row.answer = state || note.trim() ? { ...(before || {}), state, note: note.trim() } : null;
    row.paint();
    refresh();
    try {
      const saved = await client.request(`${ROUTE}/${encodeURIComponent(row.item.id)}`, { method: "PUT", body: { state, note } });
      row.answer = saved.state || saved.note ? saved : null;
      row.paint();
      announce.textContent = state ? t("{title}: {state}", { title: pick(row.item.title), state: t(STATE_LABELS[state]) }) : t("Answer cleared");
    } catch (error) {
      row.answer = before;
      row.note.value = before?.note || "";
      row.paint();
      showToast(t("The answer was not saved: {error}", { error: error.message }), { error: true });
    }
    refresh();
    if (filter !== "all") refilter();
  }
  function openItem(row) {
    try { sessionStorage.setItem(LAST_KEY, row.item.id); } catch (_) { /* storage not available */ }
    go(row.item.route);
  }

  // ---------------------------------------------------------------- results
  async function copyResults() {
    try {
      await copyToClipboard(await (await readExport(client, "markdown")).text());
      showToast(t("Results copied: paste them for the developer"));
    } catch (error) { showToast(error.message, { error: true }); }
  }
  async function download(format) {
    try {
      downloadBlob(await (await readExport(client, format)).blob(), `carlegid-live-checks.${format === "json" ? "json" : "md"}`);
    } catch (error) { showToast(error.message, { error: true }); }
  }
  async function checkAgain() {
    try {
      const fresh = await client.request(ROUTE);
      data.needs = await withDevices(fresh.needs, kinds);
      for (const row of page.rows) { row.missing = missingNeeds(row.item, data.needs); row.paint(); }
      refresh();
      refilter();
      paintBanner();
    } catch (error) { showToast(error.message, { error: true }); }
  }

  // ---------------------------------------------------------------- the page
  const search = el("input.live-checks-search", { type: "search", placeholder: t("Search the checks"), "aria-label": t("Search the checks") });
  search.addEventListener("input", () => { words = fold(search.value).split(/\s+/).filter(Boolean); refilter(); });
  search.addEventListener("keydown", (event) => { if (event.key === "Escape" && search.value) { event.stopPropagation(); search.value = ""; words = []; refilter(); } });
  const banner = el("div.live-checks-banner", { role: "status" });
  function paintBanner() {
    const missing = Object.values(data.needs).filter((need) => need.available === false);
    banner.hidden = !missing.length;
    banner.replaceChildren(
      el("p.live-checks-banner-title", { text: t("Not available right now: the rows that need these are greyed out (you can still answer them).") }),
      el("ul.live-checks-banner-list", {}, missing.map((need) => el("li", { text: need.reason ? `${pick(need.label)}: ${t(need.reason)}` : pick(need.label) }))),
      el("button.button.small", { type: "button", text: t("Check again"), onclick: () => checkAgain() }));
  }
  paintBanner();
  root.replaceChildren(el("div.live-checks-inner", {}, [
    el("header.live-checks-header", {}, [
      el("button.live-checks-sidebar-button", { type: "button", title: t("Open sidebar"), "aria-label": t("Open sidebar"),
        onclick: () => document.getElementById("sidebar-open")?.click(), text: "≡" }),
      el("h1.live-checks-title", { text: t("Live checks") }),
      el("span.live-checks-version", { text: data.version })]),
    el("p.live-checks-lead", { text: t("Features built and tested, waiting for you to try them once for real. Follow the steps, then mark each one: the developer reads your answers and fixes what does not work.") }),
    el("div.live-checks-progress", {}, [overall.node, summary]),
    banner,
    el("div.live-checks-toolbar", {}, [
      el("div.live-checks-filters", { role: "group", "aria-label": t("Show") }, filterButtons.map((button) => button.node)),
      search,
      el("div.live-checks-actions", {}, [
        el("button.button.primary", { type: "button", text: t("Copy results"), onclick: () => copyResults() }),
        el("button.button", { type: "button", text: t("Markdown"), title: t("Download the results as Markdown"), onclick: () => download("markdown") }),
        el("button.button", { type: "button", text: t("JSON"), title: t("Download the results as JSON"), onclick: () => download("json") })])]),
    el("p.live-checks-keys", { text: t("Keys: ↑ ↓ or J K move · 1 works · 2 does not work · 3 skip · 0 clears · N note · O opens the place · / search") }),
    announce,
    ...sections.map((section) => section.node),
    empty]));
  refresh();
  refilter();

  // ---------------------------------------------------------------- keys
  const visibleRows = () => page.rows.filter((row) => !row.node.hidden && !row.node.parentElement?.hidden);
  const move = (step) => {
    const rows = visibleRows();
    if (!rows.length) return;
    const at = rows.indexOf(current);
    const next = rows[at < 0 ? 0 : Math.min(rows.length - 1, Math.max(0, at + step))];
    next.node.focus({ preventScroll: true });
    next.node.scrollIntoView?.({ block: "nearest", behavior: scrollBehavior() });
  };
  const onKey = (event) => {
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    const typing = /^(input|textarea|select)$/i.test(event.target?.tagName || "");
    if (typing) return;
    const key = event.key.toLowerCase();
    if (key === "/") { event.preventDefault(); search.focus(); return; }
    if (key === "arrowdown" || key === "j") { event.preventDefault(); move(1); return; }
    if (key === "arrowup" || key === "k") { event.preventDefault(); move(-1); return; }
    const row = current && root.contains(document.activeElement) ? current : null;
    if (!row) return;
    if (key in KEYS_TO_STATES) { event.preventDefault(); answer(row, KEYS_TO_STATES[key]); }
    else if (key === "n") { event.preventDefault(); row.note.focus(); }
    else if (key === "o" || (key === "enter" && event.target === row.node)) { event.preventDefault(); openItem(row); }
  };
  root.addEventListener("keydown", onKey);

  const onClick = (event) => { if (event.target?.closest?.(LEAVING)) page.close(); };
  const onHash = () => { if (!PAGE_HASH.test(location.hash)) page.close(); };
  page.close = () => {
    if (active !== page) return;
    active = null;
    root.removeEventListener("keydown", onKey);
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
  let last = null;
  try { last = sessionStorage.getItem(LAST_KEY); } catch (_) { /* storage not available */ }
  const back = page.rows.find((row) => row.item.id === last);
  if (back) { back.node.scrollIntoView?.({ block: "center" }); back.node.focus({ preventScroll: true }); }
  return page;
}

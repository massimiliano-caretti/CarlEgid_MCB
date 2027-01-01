/**
 * The parts of the Live checks page (live_checks_page.js): what a row says, the counts and bars, the filters and the
 * places a row leads to. Pure helpers and small builders; the page keeps the state and the engine calls.
 *
 *   ENTRIES              address -> the More entry that opens that page (a click on it opens the page as the owner
 *                        would; tests/unit/api/test_live_checks_routes.py checks every item's address is here)
 *   SETTINGS_CATALOGS    a Settings text whose translation lives in a page's own catalog (loaded before the search)
 *   missingNeeds(...)    the needs of a row missing right now, with their reasons
 *   counts / matches     the progress numbers and the filter + search of one row
 *   progressBar(...)     a bar in three colours (works, does not work, skipped) with its text for screen readers
 */

import { currentLanguage, mark, t } from "../i18n/index.js";
import { el } from "../utils/dom.js";

export const STATES = ["works", "fails", "skip"];
export const FILTERS = [["all", mark("All")], ["todo", mark("To do")], ["fails", mark("Does not work")],
  ["done", mark("Done")], ["unavailable", mark("Unavailable")]];
export const STATE_LABELS = { works: mark("Works"), fails: mark("Does not work"), skip: mark("Skip") };
export const STATE_GLYPHS = { works: "✓", fails: "✗", skip: "–" };
export const KEYS_TO_STATES = { 1: "works", 2: "fails", 3: "skip", 0: "" };

export const ENTRIES = {
  "#/training": "open-training", "#/model-arena": "open-model-arena", "#/model-hub": "open-model-hub",
  "#/data-builder": "open-data-builder", "#/gallery": "open-gallery", "#/media-studio": "open-media-studio",
  "#/media-studio/audio": "open-media-audio", "#/media-studio/translate": "open-media-translate",
  "#/media-studio/video": "open-media-video", "#/api-monitor": "open-api-monitor",
  "#/cache-cleanup": "open-cache-cleanup", "#/channels": "open-team-channels", "#/metrics": "open-metrics",
  "#/admin": "open-admin", "#/artifacts": "open-artifacts",
};
export const SETTINGS_CATALOGS = {};   // empty since "Updates" moved to the main catalog (UX-1, 2026-12-19)

/** The text of `field` ({en, it, ...}) in the interface's language, English when it has none. */
export function pick(field) {
  if (!field || typeof field !== "object") return String(field ?? "");
  return field[currentLanguage()] || field.en || "";
}

/** Lower case, no accents: what the search compares. @param {string} text */
export function fold(text) {
  return String(text || "").normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
}

/** The needs of `item` missing right now: [{name, label, reason}]. */
export function missingNeeds(item, needs) {
  return (item.needs || []).filter((name) => needs[name]?.available === false)
    .map((name) => ({ name, label: pick(needs[name].label) || name, reason: needs[name].reason ? t(needs[name].reason) : "" }));
}

/** The words a row is found by: its id, title, steps and expected result (the language shown and English). */
export function searchText(item) {
  const parts = [item.id, item.route];
  for (const field of [item.title, item.expected]) parts.push(pick(field), field?.en || "");
  for (const steps of [pick(item.steps), item.steps?.en]) parts.push(...(Array.isArray(steps) ? steps : []));
  return fold(parts.join(" "));
}

/** Whether a row shows under `filter` and `query` (folded words, every one somewhere). */
export function matches(row, filter, words) {
  const state = row.answer?.state || "";
  const shown = filter === "all" || (filter === "todo" && !state) || (filter === "fails" && state === "fails")
    || (filter === "done" && Boolean(state)) || (filter === "unavailable" && row.missing.length > 0);
  return shown && words.every((word) => row.text.includes(word));
}

/** {total, works, fails, skip, done, todo, unavailable} over `rows`. */
export function counts(rows) {
  const result = { total: rows.length, works: 0, fails: 0, skip: 0, done: 0, todo: 0, unavailable: 0 };
  for (const row of rows) {
    const state = row.answer?.state || "";
    if (state) { result[state] += 1; result.done += 1; } else result.todo += 1;
    if (row.missing.length) result.unavailable += 1;
  }
  return result;
}

/** A progress bar: one segment per answer kind, sized by share, with a text for screen readers. */
export function progressBar(className = "") {
  const parts = Object.fromEntries(STATES.map((state) => [state, el(`span.live-checks-bar-part.${state}`)]));
  const bar = el(`div.live-checks-bar${className ? `.${className}` : ""}`, { role: "img" }, STATES.map((state) => parts[state]));
  return {
    node: bar,
    update(sum) {
      for (const state of STATES) parts[state].style.width = sum.total ? `${(100 * sum[state]) / sum.total}%` : "0%";
      bar.setAttribute("aria-label", t("{done} of {total} checked: {works} work, {fails} do not work, {skip} skipped",
        { done: sum.done, total: sum.total, works: sum.works, fails: sum.fails, skip: sum.skip }));
    },
  };
}

/** The words of the summary line under the title. */
export function summaryText(sum) {
  return t("{done} of {total} checked · {works} work · {fails} do not work · {skip} skipped",
    { done: sum.done, total: sum.total, works: sum.works, fails: sum.fails, skip: sum.skip });
}

/** "Answered on {date} · {version}" for a stored answer, "" without one. */
export function answeredText(answer) {
  if (!answer?.state && !answer?.note) return "";
  const when = answer.at ? new Date(answer.at) : null;
  const date = when && !Number.isNaN(when.getTime())
    ? when.toLocaleString(currentLanguage(), { dateStyle: "medium", timeStyle: "short" }) : "";
  return t("Answered {date} · {version}", { date, version: answer.version || "" });
}

/** The visible name of the element a route leads to (the More entry, a Settings section, a button), or the route. */
export function placeName(route) {
  const text = (node) => (node?.querySelector?.(".row-label")?.textContent || node?.getAttribute?.("title")
    || node?.getAttribute?.("aria-label") || node?.querySelector?.("span")?.textContent || node?.textContent || "").trim();
  if (route.startsWith("settings:")) return `${t("Settings")} › ${t(route.slice(9))}`;
  if (route.startsWith("click:")) return text(document.querySelector?.(route.slice(6))) || route.slice(6);
  const entry = ENTRIES[route] ? document.getElementById(ENTRIES[route]) : null;
  return text(entry) || route;
}

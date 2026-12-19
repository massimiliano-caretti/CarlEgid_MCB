// @ts-check
/**
 * Settings in two views (UX-1 P3 and P4, docs/documenti_di_piano/UX_COMPLEXITY.md), chosen with the toggle at the top
 * of Settings and remembered per browser (state/settings_view.js, which also settles a browser's first view):
 *
 *   Simple   the essential sections (SIMPLE_SECTIONS: General, Updates, Appearance, Interface, Voice, Security, Folder
 *            permissions, Backups, Health, the models); the long lists of FOLDED_SECTIONS (Native connectors, News
 *            sources) show their heading and one summary line ("53 connectors, 3 on · Manage") that opens the list in
 *            place; a card at the end says how many sections Expert adds and switches to it
 *   Expert   every section, exactly as before
 *
 * Nothing is removed and no setting changes: the sections of Expert stay in the page, set aside by a class
 * (css/dialogs.css), so the command palette keeps learning every heading. Settings switches to Expert by itself,
 * for this opening only (the stored choice stays), when what is looked for is not in Simple:
 *   - a search (the box in the header) that matches a setting of an Expert section or of a folded list;
 *   - a link that opens Settings at a place: revealInSettings(node) (the command palette), or a caller that scrolled
 *     Settings to its place before the view applied (the view applies in a microtask after the opening, so a
 *     synchronous "open Settings, scroll to X", composer_connectors.js openConnectorSettings, is seen as such).
 * Sections are told by their heading (h3) in the interface's language; those loaded later (a module fetched when
 * Settings opens) are sorted as they arrive (a MutationObserver).
 */

import { mark, t } from "../i18n/index.js";
import { currentView, rememberView } from "../state/settings_view.js";
import { el } from "../utils/dom.js";
import { openDialog } from "./dialog.js";
import { settingsFilterBox } from "./interface_settings.js";

export const SIMPLE_SECTIONS = [mark("General"), mark("Updates"), mark("Appearance"), mark("Interface"), mark("Voice"),
  mark("Security"), mark("Folder permissions"), mark("Backups"), mark("Health"), mark("Models and engines"),
  mark("Models")];
// A long list shown folded in Simple: its heading -> how its summary counts the rows
export const FOLDED_SECTIONS = { [mark("Native connectors")]: "connectors", [mark("News sources")]: "news" };

const SIMPLE = "settings-simple";
const EXPERT = "settings-expert-only";
const FOLD = "settings-fold-body";
const SUMMARY = "settings-fold-summary";
const MORE = "settings-more-card";
const SKIP = new Set([SUMMARY, MORE, "settings-filter-status"]);

/** @type {WeakMap<Element, any>} the state of each open Settings body */
const views = new WeakMap();

/** The summary line of a folded list: its rows and how many are on, from the list as drawn. @param {Element[]} blocks */
export function foldSummary(kind, blocks) {
  const rows = blocks.flatMap((block) => [...block.querySelectorAll(".memory-item")]);
  const on = kind === "news"
    ? rows.filter((row) => /** @type {HTMLInputElement|null} */ (row.querySelector("input[type=checkbox]"))?.checked).length
    : rows.filter((row) => row.querySelector(".memory-type")?.textContent === t("on")).length;
  return kind === "news" ? t("{total} sources, {on} on", { total: rows.length, on })
    : t("{total} connectors, {on} on", { total: rows.length, on });
}

/** The sections of `body` in order: each heading with its blocks (a block loaded later holds its own headings). */
export function sectionsOfView(body) {
  /** @type {{heading: Element, title: string, blocks: Element[]}[]} */
  const sections = [];
  /** @type {Element[]} the blocks before the first heading (the search's status line...) */
  const loose = [];
  const visit = (/** @type {Element} */ container) => {
    for (const child of [...container.children]) {
      if ([...SKIP].some((name) => child.classList.contains(name))) continue;
      if (child.tagName === "H3") {
        sections.push({ heading: child, title: (child.textContent || "").trim(), blocks: [] });
      } else if (child.querySelector("h3")) {
        child.classList.remove(EXPERT, FOLD);                // a wrapper: its own headings sort its children
        visit(child);
      } else {
        (sections.length ? sections[sections.length - 1].blocks : loose).push(child);
      }
    }
  };
  visit(body);
  return sections;
}

/** Sorts the body's sections for its state (classes only); returns how many sections Expert adds. */
function sortSections(body, state) {
  const simple = new Set(SIMPLE_SECTIONS.map((title) => t(title)));
  const folded = new Map(Object.entries(FOLDED_SECTIONS).map(([title, kind]) => [t(title), kind]));
  let extra = 0;
  for (const section of sectionsOfView(body)) {
    const kind = folded.get(section.title);
    const expertOnly = !kind && !simple.has(section.title);
    extra += expertOnly ? 1 : 0;
    for (const node of [section.heading, ...section.blocks]) node.classList.toggle(EXPERT, expertOnly);
    const fold = Boolean(kind) && !state.unfolded.has(section.title);
    section.blocks.forEach((node) => node.classList.toggle(FOLD, fold));
    const next = /** @type {HTMLElement|null} */ (section.heading.nextElementSibling);
    let summary = next?.classList.contains(SUMMARY) ? next : null;
    if (!kind) { summary?.remove(); continue; }
    if (!summary) {
      summary = el(`div.${SUMMARY}`, {}, [el("span.settings-fold-text"), el("button.button.small", { type: "button",
        text: t("Manage"), onclick: () => { state.unfolded.add(section.title); refresh(body); } })]);
      section.heading.after(summary);
    }
    summary.hidden = !fold;
    const text = foldSummary(kind, section.blocks);
    const line = summary.querySelector(".settings-fold-text");
    if (line && line.textContent !== text) line.textContent = text;
  }
  return extra;
}

/** Applies the state to the body: the view's class, the toggle, the closing card. */
function paint(body, state) {
  state.extra = sortSections(body, state);
  const simple = state.view === "simple";
  body.classList.toggle(SIMPLE, simple);
  state.toggle.dataset.view = state.view;
  for (const button of state.toggle.querySelectorAll("button")) {
    const on = button.dataset.view === state.view;
    button.setAttribute("aria-checked", String(on));
    button.tabIndex = on ? 0 : -1;
  }
  let card = body.querySelector(`:scope > .${MORE}`);
  if (!simple || !state.extra) { card?.remove(); return; }
  if (!card) {
    card = el(`div.${MORE}`, {}, [el("span.settings-more-text"), el("button.button.small", { type: "button",
      text: t("Show every setting"), onclick: () => setView(body, "expert", { remember: true }) })]);
  }
  if (body.lastElementChild !== card) body.append(card);
  const text = t("{count} more sections in Expert", { count: state.extra });
  const line = card.querySelector(".settings-more-text");
  if (line && line.textContent !== text) line.textContent = text;
}

/** Repaints once after the changes of this moment (a microtask: sections arriving one after another). */
function refresh(body) {
  const state = views.get(body);
  if (!state || state.queued) return;
  state.queued = true;
  queueMicrotask(() => { state.queued = false; paint(body, state); });
}

/**
 * Shows `view` in this Settings; `remember`: the person's own choice (the toggle), kept for the next openings; else
 * for this opening only. @param {Element} body @param {string} view
 */
export function setView(body, view, { remember = false } = {}) {
  const state = views.get(body);
  if (!state) return;
  if (remember) rememberView(view);
  if (state.view === view) return;
  state.view = view;
  if (!remember) {                                      // a switch Settings made by itself: the toggle says so
    state.toggle.classList.remove("settings-view-switched");
    void state.toggle.getBoundingClientRect();
    state.toggle.classList.add("settings-view-switched");
  }
  paint(body, state);
}

/** Whether `node` is set aside by the Simple view. @param {Element} node */
function setAside(node) {
  return Boolean(node.closest?.(`.${EXPERT}, .${FOLD}`));
}

/**
 * A link to `node` inside Settings: shows Expert (this opening) when Simple sets the node aside; the caller then
 * scrolls to it. Returns true when the view changed. @param {Element|null} node
 */
export function revealInSettings(node) {
  const body = node?.closest?.(".dialog-body");
  const state = body && views.get(body);
  if (!state || !node || state.view !== "simple" || !setAside(node)) return false;
  setView(body, "expert");
  return true;
}

/** The search found something Simple sets aside: Expert for this opening. @param {Element} body @param {string} text */
async function searched(body, text) {
  const state = views.get(body);
  if (!state || state.view !== "simple" || !text.trim()) return;
  const { matchesAll, queryWords, searchText } = await import("./settings_search.js");
  const words = queryWords(text);
  const aside = [...body.querySelectorAll(`.${EXPERT}, .${FOLD}`)];
  if (words.length && aside.some((node) => matchesAll(searchText(node), words))) setView(body, "expert");
}

/** The element at the top of a scrolled body (where a link brought it), or null. @param {Element} body */
function placeAtTop(body) {
  const top = body.getBoundingClientRect().top;
  const nodes = sectionsOfView(body).flatMap((section) => [section.heading, ...section.blocks]);
  return nodes.find((node) => node.getBoundingClientRect().bottom > top + 1) || null;
}

/** The Simple / Expert toggle (a radio group of two). @param {() => Element|null} bodyOf */
function viewToggle(bodyOf) {
  const choose = (view) => { const body = bodyOf(); if (body) setView(body, view, { remember: true }); };
  const option = (view, label) => el("button.settings-view-option", { type: "button", role: "radio",
    "data-view": view, "aria-checked": "false", text: label, onclick: () => choose(view) });
  const toggle = el("div.settings-view-toggle", { role: "radiogroup", "aria-label": t("Settings view"),
    title: t("Simple: the essential settings. Expert: every setting.") },
  [el("span.settings-view-thumb", { "aria-hidden": "true" }), option("simple", t("Simple")), option("expert", t("Expert"))]);
  toggle.addEventListener("keydown", (event) => {
    if (!["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(event.key)) return;
    event.preventDefault();
    const view = toggle.dataset.view === "simple" ? "expert" : "simple";
    choose(view);
    /** @type {HTMLElement|null} */ (toggle.querySelector(`[data-view="${view}"]`))?.focus();
  });
  toggle.addEventListener("animationend", () => toggle.classList.remove("settings-view-switched"));
  return toggle;
}

/**
 * Opens the Settings dialog with the view toggle and the search box in its header; returns its body. The sections are
 * rendered into it by the caller (settings_panel.js); the view applies once they are there (a microtask).
 */
export function openSettingsDialog() {
  /** @type {HTMLElement|null} */
  let opened = null;
  const toggle = viewToggle(() => opened);
  const search = settingsFilterBox();
  const header = document.createDocumentFragment();
  header.append(toggle, search);
  const { body } = openDialog(/** @type {any} */ ({ title: t("Settings"), wide: true, headerExtra: header }));
  opened = body;
  const state = { view: currentView(), toggle, unfolded: new Set(), extra: 0, queued: false };
  views.set(body, state);
  toggle.dataset.view = state.view;
  search.addEventListener("input", () => { searched(body, search.value); });
  queueMicrotask(() => {
    const scrolled = body.scrollTop > 0;                // a link already brought Settings to its place
    const place = scrolled ? placeAtTop(body) : null;
    sortSections(body, state);
    if (place && state.view === "simple" && setAside(place)) state.view = "expert";
    paint(body, state);
    if (place && scrolled) place.scrollIntoView({ block: "start" });
    if (typeof MutationObserver !== "undefined") {
      new MutationObserver(() => refresh(body)).observe(body, { childList: true, subtree: true });
    }
  });
  return body;
}

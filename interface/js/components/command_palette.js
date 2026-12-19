// @ts-check
/**
 * The command palette (UNS-19): Ctrl+P / Cmd+P (rebindable in Settings > Interface, listed in "/help") or More >
 * Command palette opens one box that finds a chat, a page, a section of Settings, a "/" command or a model by a few
 * letters in any order of words ("arena mod", "perche" for "Perché"). Its module, its stylesheet
 * (css/command_palette.css) and its translations (i18n/pages/palette) load at the first use, never at start-up.
 *
 * Keyboard first: the focus is in the box; ↑ ↓ (and Page Up / Page Down) move, Enter opens, Esc closes, Ctrl+P again
 * closes it. Accessible as an ARIA combobox with its listbox (aria-activedescendant follows the active row, a live
 * line says how many results); full width on a phone. "/" at the start keeps only the commands. The entries chosen
 * lately come first (remembered in this browser only).
 */

import { currentLanguage, mark, t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { el } from "../utils/dom.js";
import { dialogLayer, openDialog } from "./dialog.js";
import { highlightPieces, rankEntries } from "./command_palette_match.js";
import { scrollBehavior } from "../utils/motion.js";
import { revealInSettings } from "./settings_view.js";
import {
  allEntries, findInSettings, learnSettings, rememberChoice, typedEntries,
} from "./command_palette_sources.js";

const STYLE_ID = "command-palette-style";
const LIST_ID = "command-palette-list";
const SHOWN = 60;
const PAGE_STEP = 8;
const KIND_LABELS = { chat: mark("Chat"), page: mark("Page"), setting: mark("Setting"), command: mark("Command"),
  model: mark("Model"), option: mark("Option"), action: mark("Action") };

let open = null;                 // the palette shown now: { close }
let watching = false;

function loadStyle() {
  if (document.getElementById(STYLE_ID)) return Promise.resolve();
  return new Promise((resolve) => {
    document.head.append(el("link", { id: STYLE_ID, rel: "stylesheet", href: "css/command_palette.css", onload: resolve, onerror: resolve }));
  });
}

/** The open Settings dialog (the newest), or null. */
function settingsDialog() {
  const title = t("Settings");
  const dialogs = [...dialogLayer().querySelectorAll(".dialog")];
  return /** @type {HTMLElement|null} */ (dialogs.reverse().find((dialog) => dialog.querySelector("h2")?.textContent === title) || null);
}

/** From the first use on, every opening of Settings teaches the palette its sections (no cost before). */
function watchSettings() {
  if (watching || typeof MutationObserver === "undefined") return;
  watching = true;
  new MutationObserver(() => {
    const dialog = settingsDialog();
    if (dialog) learnSettings(dialog, currentLanguage());
  }).observe(dialogLayer(), { childList: true });
}

/** Opens Settings and brings `text` (a heading or any text in it) into view; `search`: also typed in its search box. */
async function openSettingsAt(text, search = false) {
  document.getElementById("open-settings")?.click();
  await new Promise((resolve) => requestAnimationFrame(() => resolve(null)));
  const dialog = settingsDialog();
  if (!dialog) return;
  learnSettings(dialog, currentLanguage());
  const box = /** @type {HTMLInputElement|null} */ (search ? dialog.querySelector(".settings-filter") : null);
  if (box) { box.value = text; box.dispatchEvent(new Event("input", { bubbles: true })); }   // UNS-20
  const target = /** @type {HTMLElement|null} */ (findInSettings(dialog, text));
  if (!target) return;
  revealInSettings(target);                      // UX-1: a section the Simple view sets aside opens in Expert
  target.scrollIntoView?.({ block: "start", behavior: scrollBehavior() });
  target.classList.add("palette-found");
  target.setAttribute("tabindex", "-1");
  target.focus?.({ preventScroll: true });
  setTimeout(() => target.classList.remove("palette-found"), 2400);
}

/** The archive (Ctrl+K) searching for `text`. */
async function searchArchive(text) {
  document.getElementById("open-archive")?.click();
  await new Promise((resolve) => requestAnimationFrame(() => resolve(null)));
  const input = /** @type {HTMLInputElement|null} */ (dialogLayer().querySelector(".archive-dialog .archive-input"));
  if (!input) return;
  input.value = text;
  input.dispatchEvent(new Event("input", { bubbles: true }));
}

/** A command that needs words after it: "/name " in the message box, where the "/" menu takes over. */
function writeCommand(text) {
  const box = /** @type {HTMLTextAreaElement|null} */ (document.querySelector("#composer textarea"));
  if (!box) return;
  box.value = text;
  box.dispatchEvent(new Event("input", { bubbles: true }));
  box.focus();
}

/** One row of the list. */
function optionRow(result, index, active) {
  const { entry, positions } = result;
  const label = el("span.palette-label", {}, highlightPieces(entry.label, positions)
    .map(([text, on]) => (on ? el("mark", { text }) : document.createTextNode(text))));
  return el(`li.palette-option${active ? ".active" : ""}`, {
    id: `palette-option-${index}`, role: "option", "aria-selected": String(active), "data-index": String(index),
  }, [
    el("span.palette-kind", { text: t(KIND_LABELS[entry.kind] || KIND_LABELS.action), "data-kind": entry.kind }),
    label,
    entry.detail ? el("span.palette-detail", { text: entry.detail }) : null,
  ]);
}

/** Closes the palette when it is open. */
export function closeCommandPalette() {
  open?.close();
}

/**
 * Opens the palette (Ctrl+P again, or a second call, closes it).
 * @param {{onSelect: (id: string) => void, commands?: () => any[]}} handlers  the sidebar's handlers
 */
export async function openCommandPalette(handlers) {
  if (open) { open.close(); return null; }
  let cancelled = false;                         // the key pressed again while its stylesheet and texts load
  open = { close: () => { cancelled = true; } };
  await Promise.all([loadStyle(), loadPageCatalog("palette")]);
  if (cancelled) { open = null; return null; }
  watchSettings();
  const entries = allEntries({ handlers, language: currentLanguage(), openSettingsAt, writeCommand });
  const input = /** @type {HTMLInputElement} */ (el("input.palette-input", {
    type: "text", role: "combobox", "aria-expanded": "true", "aria-controls": LIST_ID, "aria-autocomplete": "list",
    "aria-label": t("Find a chat, a page, a setting, a command or a model"), autocomplete: "off", spellcheck: "false",
    placeholder: t("Type to find: chats, pages, settings, /commands, models"),
  }));
  const list = el(`ul.palette-list#${LIST_ID}`, { role: "listbox", "aria-label": t("What the palette found") });
  const status = el("p.palette-status", { role: "status", "aria-live": "polite" });
  const dialog = openDialog(/** @type {any} */ ({ title: t("Command palette"), onClose: () => { open = null; } }));
  dialog.dialog.classList.add("palette-dialog");
  dialog.body.append(input, list, status,
    el("p.palette-hint", { text: t("↑ ↓ to move · Enter to open · Esc to close · \"/\" for the commands only") }));
  open = { close: dialog.close };

  let results = [];
  let active = 0;
  const render = () => {
    const query = input.value;
    results = rankEntries(entries, query, SHOWN);
    for (const extra of typedEntries(query, { searchArchive, searchSettings: (text) => openSettingsAt(text, true) })) {
      results.push({ entry: extra, score: 0, positions: [] });
    }
    active = Math.min(active, Math.max(0, results.length - 1));
    list.replaceChildren(...results.map((result, index) => optionRow(result, index, index === active)));
    input.setAttribute("aria-activedescendant", results.length ? `palette-option-${active}` : "");
    status.textContent = results.length ? t("{count} results", { count: results.length }) : t("Nothing found");
  };
  const move = (to) => {
    if (!results.length) return;
    list.querySelector(`#palette-option-${active}`)?.classList.remove("active");
    list.querySelector(`#palette-option-${active}`)?.setAttribute("aria-selected", "false");
    active = (to + results.length) % results.length;
    const row = list.querySelector(`#palette-option-${active}`);
    row?.classList.add("active");
    row?.setAttribute("aria-selected", "true");
    row?.scrollIntoView?.({ block: "nearest" });
    input.setAttribute("aria-activedescendant", `palette-option-${active}`);
  };
  const choose = (index) => {
    const result = results[index];
    if (!result) return;
    rememberChoice(result.entry.key);
    dialog.close();
    result.entry.run();
  };
  input.addEventListener("input", () => { active = 0; render(); });
  input.addEventListener("keydown", (event) => {
    const steps = { ArrowDown: 1, ArrowUp: -1, PageDown: PAGE_STEP, PageUp: -PAGE_STEP };
    if (event.key in steps) {
      event.preventDefault();
      const step = steps[event.key];
      move(Math.abs(step) === 1 ? active + step : Math.max(0, Math.min(results.length - 1, active + step)));
    } else if (event.key === "Enter" && !event.isComposing) {
      event.preventDefault();
      choose(active);
    }
  });
  list.addEventListener("mousedown", (event) => event.preventDefault());       // the focus stays in the box
  list.addEventListener("click", (event) => {
    const row = /** @type {HTMLElement|null} */ (/** @type {HTMLElement} */ (event.target).closest?.("[data-index]"));
    if (row) choose(Number(row.dataset.index));
  });
  render();
  input.focus();
  return open;
}

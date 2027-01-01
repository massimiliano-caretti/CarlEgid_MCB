// @ts-check
/**
 * The search of Settings (UNS-20): the box in the header of Settings (interface_settings.js settingsFilterBox) keeps
 * only the sections and the single settings whose words match what is typed, in the interface's language, with the
 * same folding as the command palette (command_palette_match.js: no accents, no case, every word anywhere). Loaded
 * at the first letter typed, with its translations (i18n/pages/appearance).
 *
 *   a section (its h3) that matches       stays whole
 *   otherwise each block under it         stays when it matches (with its sub-heading, h4, for context), else is set
 *                                         aside (class settings-filter-out) until the box is cleared
 *   Enter                                 goes to the first match (its first control gets the focus)
 *   Esc                                   clears the box (with the box already empty, Settings closes as before)
 *
 * Nothing is removed or hidden for good: clearing the box gives back every section and switch. Sections that arrive
 * later (a list read from the engine) are filtered as they arrive. The command palette's "Search the settings for …"
 * fills this box.
 */

import { t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { el } from "../utils/dom.js";
import { fold } from "./command_palette_match.js";

const OUT = "settings-filter-out";
const MATCH = "settings-match";
const CONTROLS = "input:not([type=hidden]), select, textarea, button, summary";

/** The words of a query, folded. @param {string} text */
export function queryWords(text) {
  return fold(text).split(/\s+/).filter(Boolean);
}

/** @param {string} text @param {string[]} words */
export function matchesAll(text, words) {
  const folded = fold(text);
  return words.every((word) => folded.includes(word));
}

/** The text a block is found by: its words, the options of its lists and the names of its buttons. @param {Element} node */
export function searchText(node) {
  const extra = [...node.querySelectorAll?.("[title], [aria-label], [placeholder]") || []]
    .map((item) => `${item.getAttribute("title") || ""} ${item.getAttribute("aria-label") || ""} ${item.getAttribute("placeholder") || ""}`);
  return `${node.textContent || ""} ${extra.join(" ")}`;
}

/**
 * The sections of the body: each h3 with the blocks under it (blocks before the first h3 belong to none).
 * @param {Element} body @returns {{heading: Element|null, blocks: Element[]}[]}
 */
export function sectionsOf(body) {
  const sections = [{ heading: /** @type {Element|null} */ (null), blocks: /** @type {Element[]} */ ([]) }];
  for (const child of [...body.children]) {
    if (child.classList.contains("settings-filter-status")) continue;
    if (child.tagName.toLowerCase() === "h3") sections.push({ heading: child, blocks: [] });
    else sections[sections.length - 1].blocks.push(child);
  }
  return sections.filter((section) => section.heading || section.blocks.length);
}

/**
 * Filters the body for `text`; returns the elements that matched (in order). An empty text gives everything back.
 * @param {Element} body @param {string} text
 */
export function filterSettings(body, text) {
  const words = queryWords(text);
  const found = [];
  for (const section of sectionsOf(body)) {
    const all = [section.heading, ...section.blocks].filter(Boolean);
    all.forEach((node) => { node.classList.remove(OUT); node.classList.remove(MATCH); });
    if (!words.length) continue;
    if (section.heading && matchesAll(section.heading.textContent || "", words)) {
      section.heading.classList.add(MATCH);
      found.push(section.heading);
      continue;
    }
    let shown = false;
    let subheading = /** @type {Element|null} */ (null);
    let subheadingShown = false;
    let underMatch = false;                      // under a sub-heading that matched: its blocks stay
    for (const block of section.blocks) {
      if (block.tagName.toLowerCase() === "h4") {
        subheading = block;
        underMatch = subheadingShown = matchesAll(block.textContent || "", words);
        if (underMatch) { block.classList.add(MATCH); found.push(block); shown = true; } else block.classList.add(OUT);
        continue;
      }
      if (underMatch || matchesAll(searchText(block), words)) {
        if (!underMatch) { block.classList.add(MATCH); found.push(block); }
        shown = true;
        if (subheading && !subheadingShown) { subheading.classList.remove(OUT); subheadingShown = true; }
      } else {
        block.classList.add(OUT);
      }
    }
    if (section.heading && !shown) section.heading.classList.add(OUT);
  }
  return found;
}

/** The status line under the header: how many matches, or none. @param {Element} body */
function statusLine(body) {
  let line = body.querySelector(".settings-filter-status");
  if (!line) {
    line = el("p.muted.settings-filter-status", { role: "status", "aria-live": "polite" });
    body.prepend(line);
  }
  return line;
}

/** Goes to an element: into view, its first control focused. @param {Element} node */
function goTo(node) {
  node.scrollIntoView?.({ block: "center" });
  const control = node.matches?.(CONTROLS) ? node : node.querySelector?.(CONTROLS);
  /** @type {any} */ (control || node).focus?.({ preventScroll: true });
}

/**
 * Wires the box to the Settings body it sits above and filters for what it already holds.
 * @param {HTMLInputElement} input @param {Element} [body]
 */
export async function attachSettingsSearch(input, body) {
  await loadPageCatalog("appearance");
  const target = body || input.closest(".dialog")?.querySelector(".dialog-body");
  if (!target) return;
  let found = [];
  const run = () => {
    found = filterSettings(target, input.value);
    const line = statusLine(target);
    line.textContent = !input.value.trim() ? "" : found.length
      ? t("{count} matching settings · Enter to go to the first", { count: found.length })
      : t("No setting matches “{text}”", { text: input.value.trim() });
  };
  input.addEventListener("input", run);
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && found.length) { event.preventDefault(); goTo(found[0]); }
    if (event.key === "Escape" && input.value) {
      event.preventDefault();
      event.stopImmediatePropagation();
      input.value = "";
      run();
    }
  });
  if (typeof MutationObserver !== "undefined") {
    new MutationObserver(() => { if (input.value.trim()) run(); }).observe(target, { childList: true });
  }
  run();
}

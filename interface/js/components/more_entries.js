// @ts-check
/**
 * What the sidebar's More lists (UX-1 P1 and P2, docs/documenti_di_piano/UX_COMPLEXITY.md). Started by app_shell.js;
 * nothing is removed, an entry set aside comes back as soon as its reason goes:
 *
 *   P1   an entry of a feature out of the profile carries data-feature in index.html (css/features.css hides it);
 *        tests/interface/test_ux_simple_view.py keeps every entry whose page belongs to a feature marked with it.
 *        A group whose entries are all set aside goes with its title (app_shell.js startMoreGroups, listedEntry).
 *   P2   an entry that leads only to a feature switched off in its own setting (GET /api/config switched_off,
 *        engine/api/settings_view.py; SWITCHED_ENTRIES below) carries data-switched-off while it is off
 *        (css/sidebar.css sets it aside). Its setting stays where it is, and the command palette still finds the
 *        entry, marked "switched off in its setting" (command_palette_sources.js pageEntries).
 */

import { appState } from "../state/app_state.js";

/** The names the engine sends -> the More entry each one sets aside. */
export const SWITCHED_ENTRIES = { "api-monitor": "open-api-monitor" };

/** Marks the entries whose own setting is off in `config` (and unmarks the others). @param {any} config */
export function applySwitchedOff(config, root = document) {
  const off = new Set(Array.isArray(config?.switched_off) ? config.switched_off : []);
  for (const [name, id] of Object.entries(SWITCHED_ENTRIES)) {
    const entry = /** @type {HTMLElement|null} */ (root.getElementById(id));
    if (!entry) continue;
    if (off.has(name)) entry.dataset.switchedOff = "";
    else delete entry.dataset.switchedOff;
  }
}

/** Whether More lists an entry now: not hidden (not this account's), its feature runs, not switched off. */
export function listedEntry(/** @type {HTMLElement} */ entry) {
  return !entry.hidden && getComputedStyle(entry).display !== "none";
}

/** The entries switched off, now and at every change of the engine's config. */
export function startMoreEntries() {
  const update = () => applySwitchedOff(appState.get("config"));
  appState.on("config", update);
  update();
}

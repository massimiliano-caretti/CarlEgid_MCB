// @ts-check
/**
 * The owner's enabled interface mods applied to the page (RG-9, GET /api/interface-mods, interface.mods): read when
 * the browser is idle after start-up (appearance_sync.js) and again after every change in Settings > Mods.
 *   theme     interface_mods_theme.js: one <style> of design tokens, the message box pinned to its own look
 *   command   interface_mods_commands.js: entries of the "/" menu's list (appState.modCommands)
 *   panel     interface_mods_panels.js, loaded only when a panel is enabled (or the column must go)
 *   status    interface_mods_status.js, loaded only when a status segment is enabled (or the top bar's line must go)
 *
 *  applyMods(client, view)   view = the route's answer (on=false: nothing applied, what was applied goes)
 *  loadMods(client)          reads the view and applies it; not the owner or an engine without it: nothing
 */

import { setModCommands } from "./interface_mods_commands.js";
import { applyModTheme } from "./interface_mods_theme.js";

/** @param {any} client @param {any} view */
export async function applyMods(client, view) {
  const mods = view?.on && Array.isArray(view.mods) ? view.mods : [];
  applyModTheme(view?.on ? view.theme : null);
  setModCommands(mods);
  if (mods.some((mod) => mod.kind === "panel" && mod.enabled) || document.getElementById("mod-panels")) {
    const { showPanels } = await import("./interface_mods_panels.js");
    showPanels(client, mods);
  }
  if (mods.some((mod) => mod.kind === "status" && mod.enabled) || document.getElementById("mod-status")) {
    const { showStatus } = await import("./interface_mods_status.js");
    showStatus(client, mods);
  }
}

/** @param {any} client */
export async function loadMods(client) {
  let view = null;
  try {
    view = await client.request("/api/interface-mods");
  } catch (_) { /* not the owner, or an engine without it */ }
  await applyMods(client, view);
}

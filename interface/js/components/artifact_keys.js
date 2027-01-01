// @ts-check
/**
 * The artifact panel's keyboard shortcuts (fixed, listed in /help: state/keybindings.js FIXED_SHORTCUTS):
 *   Ctrl+Shift+A   hides the panel, or opens the last artifact it showed again (artifact_panel.js togglePanel)
 *   Ctrl+.         switches the open panel between Preview and Code (toggleMode)
 * Installed once when the message box loads (artifact_chat_chip.js imports it); the panel and the viewer modules
 * load only at the first use. Not while a dialog is open. A page inside the panel's frame keeps its own keys.
 */

import { eventMatches } from "../state/keybindings.js";

export const PANEL_KEYS = "Ctrl+Shift+A";
export const MODE_KEYS = "Ctrl+.";

/**
 * What a key press does: "panel", "mode" or "" (nothing).
 * @param {KeyboardEvent} event
 * @param {boolean} panelOpen
 */
export function shortcutOf(event, panelOpen) {
  if (eventMatches(event, PANEL_KEYS)) return "panel";
  if (eventMatches(event, MODE_KEYS) && panelOpen) return "mode";
  return "";
}

/** @param {string} which @param {any} client */
async function run(which, client) {
  const panel = await import("./artifact_panel.js");
  if (which === "mode") { panel.toggleMode(); return; }
  const open = (/** @type {any} */ given, /** @type {string} */ id) =>
    import("./artifact_viewer.js").then((m) => m.openArtifactViewer(given, id));
  if (!panel.togglePanel(open, client)) {
    const [{ showToast }, { t }] = await Promise.all([import("./toast.js"), import("../i18n/index.js")]);
    showToast(t("Nothing has been opened in the panel yet"));
  }
}

/**
 * Listens on `target` (the document). Returns the function that stops it.
 * @param {Document} target
 * @param {() => any} [client] the engine client, when the page has one (the last artifact keeps its own)
 */
export function installArtifactKeys(target, client = () => null) {
  const onKey = (/** @type {Event} */ event) => {
    const key = /** @type {KeyboardEvent} */ (event);
    if (key.defaultPrevented || document.querySelector?.(".dialog-backdrop")) return;
    const panel = document.getElementById?.("artifact-panel");
    const which = shortcutOf(key, Boolean(panel && !panel.hidden));
    if (!which) return;
    key.preventDefault();
    run(which, client());
  };
  target.addEventListener("keydown", onKey);
  return () => target.removeEventListener("keydown", onKey);
}

const page = /** @type {any} */ (typeof window !== "undefined" ? window : null);
if (page && typeof document !== "undefined" && typeof document.addEventListener === "function" && !page.carlegidArtifactKeys) {
  page.carlegidArtifactKeys = installArtifactKeys(document);
}

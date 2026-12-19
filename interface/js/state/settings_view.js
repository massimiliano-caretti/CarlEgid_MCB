// @ts-check
/**
 * The view of Settings, remembered per browser (UX-1 P3, docs/documenti_di_piano/UX_COMPLEXITY.md): "simple" (the
 * essential sections, components/settings_view.js) or "expert" (every section, as before). Nothing else reads it and
 * no setting changes with it.
 *
 * A browser's first view is settled once, at its first page load after this version, when the engine's config arrives
 * (settleSettingsView, app_shell.js), and stored in localStorage carlegid.settingsView; the toggle at the top of
 * Settings changes it from then on. It is Expert unless the install AND the browser are fresh:
 *   - the browser already held CarlEgid's state when this page loaded: any carlegid.* key but the session ones
 *     (BROWSER_HAD_STATE, read when this module loads, before this page writes anything: main.js imports it first);
 *   - or the engine says the install is in use: GET /api/config settings_view "expert" (a message in its chat
 *     database, engine/api/settings_view.py);
 *   - or the engine is older and does not say (no settings_view): Expert, as before.
 * Only a new install opened in a browser that never held CarlEgid starts Simple; the owner's install (its chats, its
 * browsers' state) starts Expert.
 */

export const VIEW_KEY = "carlegid.settingsView";
export const VIEWS = ["simple", "expert"];
// The sign-in of this browser, not a state of the interface: a new install's first page writes them itself
const SESSION_KEYS = new Set(["carlegid.localProof", "carlegid.sessionToken", "carlegid.oidcPending"]);

/** Whether `storage` holds any of CarlEgid's interface state (its session keys aside). @param {Storage|null} storage */
export function heldState(storage) {
  try {
    if (!storage) return false;
    for (let index = 0; index < storage.length; index += 1) {
      const key = storage.key(index) || "";
      if (key.startsWith("carlegid.") && !SESSION_KEYS.has(key)) return true;
    }
  } catch (_) { /* storage not available */ }
  return false;
}

function browserStorage() {
  try { return typeof localStorage === "undefined" ? null : localStorage; } catch (_) { return null; }
}

/** This browser held CarlEgid's state when the page loaded (read once, now). */
export const BROWSER_HAD_STATE = heldState(browserStorage());

/** The view stored in this browser, or null before it is settled. @returns {string|null} */
export function storedView(storage = browserStorage()) {
  try {
    const view = storage?.getItem(VIEW_KEY) || null;
    return view && VIEWS.includes(view) ? view : null;
  } catch (_) { return null; }
}

/** @param {string} view */
export function rememberView(view, storage = browserStorage()) {
  if (!VIEWS.includes(view)) return;
  try { storage?.setItem(VIEW_KEY, view); } catch (_) { /* storage not available: Expert next time */ }
}

/**
 * The first view of a browser: Simple only for a fresh browser on a new install (the module's comment).
 * @param {{ settings_view?: string } | null | undefined} config @param {boolean} hadState
 */
export function defaultView(config, hadState) {
  return !hadState && config?.settings_view === "simple" ? "simple" : "expert";
}

/** Settles this browser's view once (a stored one stays); returns the view. @param {any} config */
export function settleSettingsView(config, hadState = BROWSER_HAD_STATE, storage = browserStorage()) {
  const stored = storedView(storage);
  if (stored || !config) return stored || "expert";
  const view = defaultView(config, hadState);
  rememberView(view, storage);
  return view;
}

/** The view Settings opens in (Expert while nothing is stored: storage off, an engine not reached yet). */
export function currentView(storage = browserStorage()) {
  return storedView(storage) || "expert";
}

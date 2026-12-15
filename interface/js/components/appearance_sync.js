// @ts-check
/**
 * The user's look kept by the engine (UNS-20, GET / PUT /api/appearance): loaded by state/appearance.js when the
 * browser is idle after start-up (at once when the user's own picture is the wallpaper), so it costs the start nothing.
 *
 *   reading     the engine's copy wins when it is newer than this browser's, or when this browser last showed another
 *               user's look; a browser with choices the engine never had sends them (the look of before is kept)
 *   saving      every change of a choice, wherever it is made (Settings, the user menu, the editor), is sent half a
 *               second later, once
 *   picture     the user's own wallpaper, fetched with the session (never a token in a URL) and shown as a local URL
 *   first start the short appearance step (appearance_editor.js) for a user who never saw it and has no chat yet,
 *               after the other first-start dialogs are closed
 *   signing in or out reads that user's look again
 */

import { appState } from "../state/app_state.js";
import { APPEARANCE_KEYS, appearanceOf, setWallpaperPicture } from "../state/appearance.js";
import { dialogLayer } from "./dialog.js";

const SAVE_DELAY_MS = 500;
const STAMP = "appearanceSavedAt";       // preferences: when this browser's choices last changed (ISO)
const OWNER = "appearanceUser";          // preferences: whose look this browser last showed
const WELCOMED = "appearanceWelcomed";   // preferences: the first start's step was seen in this browser

/** @type {any} */
let engine = null;
let lastSeen = "";                       // the choices last seen in this browser (JSON): a change is sent
let adopting = false;                    // the engine's copy is being taken over: nothing to send
let timer = /** @type {any} */ (null);
let pictureVersion = /** @type {string|null} */ (null);
let pictureUrl = /** @type {string|null} */ (null);
let canSave = false;
let ready = /** @type {Promise<any>|null} */ (null);
let welcomeAsked = false;

function userKey() {
  return appState.get("user")?.id || "guest";
}

/** Every choice of these preferences (the defaults included), as sent and kept. @param {any} preferences */
function choicesOf(preferences) {
  return appearanceOf(preferences);
}

/** @param {any} stamp */
function time(stamp) {
  const value = Date.parse(String(stamp || ""));
  return Number.isNaN(value) ? 0 : value;
}

/**
 * Which copy wins: "engine" (adopt it), "browser" (send this one) or "same".
 * @param {{appearance: any, updated_at: string|null}} view @param {any} preferences @param {string} user
 */
export function winner(view, preferences, user) {
  const local = JSON.stringify(choicesOf(preferences));
  if (!view.appearance) return "browser";
  const remote = JSON.stringify(appearanceOf(view.appearance));
  if (remote === local) return "same";
  if (preferences[OWNER] && preferences[OWNER] !== user) return "engine";      // another user's look was shown here
  return time(view.updated_at) >= time(preferences[STAMP]) ? "engine" : "browser";
}

/** Adopts the engine's choices in this browser (each applied at once by state/appearance.js). @param {any} view */
function adopt(view) {
  const look = appearanceOf(view.appearance);
  lastSeen = JSON.stringify(look);
  adopting = true;
  try {
    for (const key of APPEARANCE_KEYS) {
      if (appState.get("preferences")[key] !== look[key]) appState.setPreference(key, look[key]);
    }
    appState.setPreference(STAMP, view.updated_at || "");
  } finally {
    adopting = false;
  }
}

async function send(extra = {}) {
  if (!engine || !canSave) return null;
  const appearance = choicesOf(appState.get("preferences"));
  try {
    const view = await engine.request("/api/appearance", { method: "PUT", body: { appearance, ...extra } });
    if (view?.updated_at && time(view.updated_at) >= time(appState.get("preferences")[STAMP])) {
      appState.setPreference(STAMP, view.updated_at);
    }
    return view;
  } catch (_) {
    return null;                         // kept in this browser; sent again at the next change
  }
}

/** A choice changed somewhere: stamped now, sent once half a second later. */
function onPreferences() {
  const now = JSON.stringify(choicesOf(appState.get("preferences")));
  if (adopting || now === lastSeen) return;
  lastSeen = now;
  appState.setPreference(STAMP, new Date().toISOString());          // back here with the same choices: nothing
  clearTimeout(timer);
  timer = setTimeout(() => { send(); }, SAVE_DELAY_MS);
  showPicture(appState.get("preferences").wallpaper === "picture" ? pictureVersion : null);
}

/** The user's own picture as the wallpaper (fetched with the session once per version). @param {string|null} version */
export async function showPicture(version) {
  const wanted = appState.get("preferences").wallpaper === "picture" && version;
  if (!wanted) { setWallpaperPicture(null); return; }
  if (pictureUrl && version === pictureVersion) { setWallpaperPicture(pictureUrl); return; }
  try {
    const response = await fetch(engine.url("/api/appearance/picture"), { headers: engine.authHeaders(), cache: "no-cache" });
    if (!response.ok) return;
    const url = URL.createObjectURL(await response.blob());
    if (pictureUrl) URL.revokeObjectURL(pictureUrl);
    pictureUrl = url;
    pictureVersion = version;
    setWallpaperPicture(url);
  } catch (_) { /* the wallpaper's fallback stays */ }
}

/** After an upload or a removal (appearance_editor.js): the engine's view of the picture. @param {any} view */
export function pictureChanged(view) {
  pictureVersion = null;
  return showPicture(view?.picture || null).then(() => { pictureVersion = view?.picture || null; });
}

/** Reads the user's look from the engine and settles which copy wins. */
export async function pull() {
  let view;
  try { view = await engine.request("/api/appearance"); } catch (_) { return null; }
  canSave = Boolean(view?.can_save);
  const preferences = appState.get("preferences");
  const side = winner(view, preferences, userKey());
  if (side === "engine") adopt(view);
  lastSeen = JSON.stringify(choicesOf(appState.get("preferences")));
  if (side === "browser" && canSave) await send();
  if (appState.get("preferences")[OWNER] !== userKey()) appState.setPreference(OWNER, userKey());
  await showPicture(view.picture || null);
  pictureVersion = view.picture || null;
  return view;
}

/** Marks the first start's step as seen, in this browser and for the user. */
export function markWelcomed() {
  appState.setPreference(WELCOMED, true);
  return send({ welcomed: true });
}

/** The first start's step: a user who never saw it nor chose a look, with no chat yet, once the other first-start dialogs are closed. @param {any} view */
async function maybeWelcome(view) {
  // the engine says so (a user who can keep a look, never welcomed, nothing chosen yet), never on a guess
  if (view?.can_save !== true || view.welcomed !== false || view.appearance !== null || appState.get("preferences")[WELCOMED]) return;
  if ((appState.get("conversations") || []).length) return;
  const layer = dialogLayer();
  if (layer?.children.length && typeof MutationObserver !== "undefined") {
    await new Promise((resolve) => {
      const watch = new MutationObserver(() => { if (!layer.children.length) { watch.disconnect(); resolve(null); } });
      watch.observe(layer, { childList: true });
    });
  }
  (await import("./appearance_editor.js")).openAppearanceStep();
}

/**
 * Starts the reading and the saving (once); resolves when the engine's copy is settled. welcome: the start-up's call
 * (state/appearance.js), the only one that may show the first start's step.
 * @param {any} client @param {{welcome?: boolean}} [options]
 */
export function startSync(client, { welcome = false } = {}) {
  engine = engine || client;
  if (!ready) {
    ready = pull().then((view) => {
      appState.on("preferences", onPreferences);
      let user = userKey();
      appState.on("user", () => { if (userKey() !== user) { user = userKey(); pull(); } });
      if (appState.get("config")?.mods) import("./interface_mods_theme.js").then((m) => m.loadModTheme(engine));   // RG-9
      return view;
    });
  }
  if (welcome && !welcomeAsked) {
    welcomeAsked = true;
    ready.then((view) => maybeWelcome(view));
  }
  return ready;
}

/** The engine client of the appearance pages. */
export function syncClient() {
  return engine;
}

/** Whether this user's choices can be kept by the engine (false: a guest from the network). */
export function canKeep() {
  return canSave;
}

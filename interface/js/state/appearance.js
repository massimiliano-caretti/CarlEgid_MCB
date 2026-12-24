// @ts-check
/**
 * The look of the interface (UNS-20): theme, contrast, accent colour, font, reading text size, motion and wallpaper.
 * Every choice is an attribute of <html> that CSS custom properties read, so a change costs no reload:
 *
 *   index.html          a few lines in <head> apply the saved choices before the first paint (no flash of the wrong
 *                       theme); they follow the same rules as attributesOf below (a test keeps them equal)
 *   css/tokens.css      dark and light, as always; css/appearance.css every other choice, linked only when one is made
 *   this module         the same rules after start-up: when a preference changes, when the system's scheme, contrast
 *                       or motion setting changes
 *
 * The choices are preferences like the others (state/app_state.js, this browser) and, per user, are kept by the
 * engine (components/appearance_sync.js, GET / PUT /api/appearance), loaded when the browser is idle.
 */

import { appState } from "./app_state.js";

/** Every choice and its values, the default first (the engine's engine/storage/user_appearance.py CHOICES). */
export const CHOICES = {
  theme: ["system", "light", "dark"],
  contrast: ["system", "standard", "more"],
  accent: ["terracotta", "ocean", "forest", "violet", "rose", "amber", "graphite"],
  font: ["system", "classic", "humanist", "book", "rounded", "legible", "dyslexic", "typewriter"],
  textSize: ["small", "normal", "large", "larger", "largest"],
  motion: ["system", "reduce"],
  wallpaper: ["none", "dawn", "aurora", "dunes", "blueprint", "dots", "waves", "grain", "earth", "picture"],
  wallpaperStrength: ["faint", "soft", "vivid"],
  earthTime: ["real", "day", "night"],          // the Earth wallpaper: the ISS now, or its next day / night stretch
  frame: ["none", "porthole"],                  // plain (the default, owner 2026-12-23), or the space station's window
  statusWords: ["playful", "plain"],            // the live activity line: a playful word while thinking, or "Thinking…"
};
export const DEFAULTS = { theme: "system", contrast: "system", accent: "terracotta", font: "system", textSize: "normal",
  motion: "system", wallpaper: "none", wallpaperStrength: "soft", earthTime: "real", frame: "none", statusWords: "playful" };
export const APPEARANCE_KEYS = /** @type {(keyof typeof DEFAULTS)[]} */ (Object.keys(DEFAULTS));
export const STYLE_ID = "appearance-style";
const STYLE_HREF = "css/appearance.css";
const PICTURE_PROPERTY = "--wallpaper-picture";

/** @type {any} */
let engine = null;                       // the engine client, once main.js has one (appearanceClient)

/** @param {string} query */
function media(query) {
  try { return Boolean(window.matchMedia?.(query).matches); } catch (_) { return false; }
}

/** The appearance choices of these preferences, every unknown value replaced by its default. @param {any} preferences */
export function appearanceOf(preferences) {
  const found = /** @type {Record<string, string>} */ ({});
  for (const key of APPEARANCE_KEYS) {
    const value = preferences?.[key];
    found[key] = CHOICES[key].includes(value) ? value : DEFAULTS[key];
  }
  return found;
}

/**
 * The attributes of <html> for these preferences (null = no attribute): data-theme as before (light / dark, none for
 * the system's), data-scheme the scheme in use, then one attribute per choice that is not the default.
 * @param {any} preferences @param {(query: string) => boolean} [matches]
 */
export function attributesOf(preferences, matches = media) {
  const look = appearanceOf(preferences);
  const theme = look.theme === "system" ? null : look.theme;
  const scheme = theme || (matches("(prefers-color-scheme: light)") ? "light" : "dark");
  const contrast = look.contrast === "more" || (look.contrast === "system" && matches("(prefers-contrast: more)"));
  const motion = look.motion === "reduce" || matches("(prefers-reduced-motion: reduce)");
  const own = (key) => (look[key] === DEFAULTS[key] ? null : look[key]);
  return {
    "data-theme": theme, "data-scheme": scheme, "data-contrast": contrast ? "more" : null, "data-accent": own("accent"),
    "data-font": own("font"), "data-text-size": own("textSize"), "data-motion": motion ? "reduce" : null,
    "data-wallpaper": own("wallpaper"), "data-wallpaper-strength": look.wallpaper === "none" ? null : own("wallpaperStrength"),
    "data-frame": own("frame"),
  };
}

// Attributes whose rules are in the stylesheets always linked (tokens.css, shell.css): they never need appearance.css
const ALWAYS_STYLED = ["data-theme", "data-scheme", "data-frame"];

/** Whether these attributes need css/appearance.css (dark and light alone are in tokens.css). @param {Record<string, string|null>} attributes */
export function needsStyle(attributes) {
  return Object.entries(attributes).some(([name, value]) => value !== null && !ALWAYS_STYLED.includes(name));
}

/** Links css/appearance.css once; resolves when it is loaded (at once when the start of the page already linked it). */
export function ensureStyle() {
  const found = /** @type {HTMLLinkElement|null} */ (document.getElementById(STYLE_ID));
  if (found) return found.dataset.loading ? new Promise((resolve) => found.addEventListener("load", resolve, { once: true })) : Promise.resolve();
  const link = Object.assign(document.createElement("link"), { id: STYLE_ID, rel: "stylesheet", href: STYLE_HREF });
  link.dataset.loading = "1";
  const done = new Promise((resolve) => {
    const finish = () => { delete link.dataset.loading; resolve(null); };
    link.addEventListener("load", finish, { once: true });
    link.addEventListener("error", finish, { once: true });
  });
  document.head.append(link);
  return done;
}

/** @param {HTMLElement} root @param {Record<string, string|null>} attributes */
function setAttributes(root, attributes) {
  for (const [name, value] of Object.entries(attributes)) {
    if (value === null) root.removeAttribute(name);
    else if (root.getAttribute(name) !== value) root.setAttribute(name, value);
  }
  root.style.colorScheme = attributes["data-scheme"] || "";
  const code = /** @type {HTMLLinkElement|null} */ (document.getElementById("hljs-theme"));
  const sheet = attributes["data-scheme"] === "light" ? "vendor/hljs-light.min.css" : "vendor/hljs-dark.min.css";
  if (code && !code.href.includes(sheet)) code.href = sheet;
}

/**
 * Applies the appearance of these preferences to the page (the extra stylesheet first when a choice needs it, so the
 * new look appears whole).
 * @param {any} [preferences] @param {HTMLElement} [root]
 */
export function applyAppearance(preferences = appState.get("preferences"), root = document.documentElement) {
  const attributes = attributesOf(preferences);
  syncEarth(attributes["data-wallpaper"] === "earth");
  if (!needsStyle(attributes) || (document.getElementById(STYLE_ID) && !document.getElementById(STYLE_ID)?.dataset.loading)) {
    setAttributes(root, attributes);
    return Promise.resolve();
  }
  return ensureStyle().then(() => setAttributes(root, attributes));
}

/** @type {Promise<() => void>|null} the "Earth from orbit" wallpaper while it is chosen (its stop function) */
let earth = null;

/** Starts or stops the animated Earth (components/earth_wallpaper.js, loaded only while it is the wallpaper). */
function syncEarth(/** @type {boolean} */ on) {
  if (on && !earth && typeof document !== "undefined") {
    earth = import("../components/earth_wallpaper.js")
      .then((module) => { const host = document.querySelector(".main"); return host ? module.startEarth(host, () => engine) : () => {}; })
      .catch(() => () => {});
  } else if (!on && earth) {
    const running = earth;
    earth = null;
    running.then((stop) => stop());
  }
}

/** The user's own wallpaper as a picture URL (null removes it). @param {string|null} url */
export function setWallpaperPicture(url, root = document.documentElement) {
  if (url) root.style?.setProperty(PICTURE_PROPERTY, `url("${url.replace(/["\\]/g, "")}")`);
  else root.style?.removeProperty(PICTURE_PROPERTY);
}

/** Start-up: applies the saved look and follows the preferences and the system's settings from now on. */
export function startAppearance() {
  applyAppearance();
  let last = JSON.stringify(appearanceOf(appState.get("preferences")));
  appState.on("preferences", (preferences) => {
    const now = JSON.stringify(appearanceOf(preferences));
    if (now !== last) { last = now; applyAppearance(preferences); }
  });
  for (const query of ["(prefers-color-scheme: dark)", "(prefers-contrast: more)", "(prefers-reduced-motion: reduce)"]) {
    window.matchMedia?.(query).addEventListener?.("change", () => applyAppearance());
  }
}

/** The engine client the appearance pages use (set by afterStartAppearance). */
export function appearanceClient() {
  return engine;
}

/**
 * After start-up (main.js): the user's look kept by the engine, read when the browser is idle (at once when their own
 * picture is the wallpaper), and the appearance step of a first start.
 * @param {any} client
 */
/** The engine client as soon as main.js makes it, before any sign-in (the Earth wallpaper's live data). */
export function appearanceEngine(client) {
  engine = engine || client;
}

export function afterStartAppearance(client) {
  engine = client;
  const run = () => import("../components/appearance_sync.js").then((sync) => sync.startSync(client, { welcome: true })).catch(() => {});
  if (appearanceOf(appState.get("preferences")).wallpaper === "picture") run();
  else if (typeof window.requestIdleCallback === "function") window.requestIdleCallback(() => run(), { timeout: 4000 });
  else setTimeout(run, 1500);
}

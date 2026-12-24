// @ts-check
/**
 * The appearance editor (UNS-20): Settings > Appearance, the user menu's Appearance and the short step of the first
 * start. Loaded the first time one of them opens, with its stylesheet (css/appearance_editor.css), the looks
 * (css/appearance.css) and its translations (i18n/pages/appearance): nothing at start-up.
 *
 *   theme          the system's, light, dark                  contrast     the system's, standard, high (WCAG AAA)
 *   accent colour  seven, each AA on its scheme                font         families already on this computer; each
 *   text size      five steps of the reading text                          says which one it found (none downloaded)
 *   motion         reduced: no animation, no transition       wallpaper    seven drawn from the theme's colours, or
 *                                                                          the user's own picture; three strengths
 * Every change shows at once (no reload) and is kept with the account (appearance_sync.js).
 */

import { t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { appState } from "../state/app_state.js";
import { APPEARANCE_KEYS, DEFAULTS, appearanceClient, appearanceOf, ensureStyle } from "../state/appearance.js";
import { el } from "../utils/dom.js";
import { choiceGroup, followPreferences } from "./appearance_choices.js";
import { pictureControls } from "./appearance_picture.js";
import { markWelcomed, startSync } from "./appearance_sync.js";
import { openDialog } from "./dialog.js";

const STYLE_ID = "appearance-editor-style";
const GENERIC = new Set(["serif", "sans-serif", "monospace", "cursive", "fantasy", "system-ui", "ui-rounded", "ui-serif",
  "ui-monospace", "ui-sans-serif", "-apple-system", "emoji", "math", "fangsong"]);

function loadStyle() {
  if (document.getElementById(STYLE_ID)) return Promise.resolve();
  return new Promise((resolve) => {
    document.head.append(el("link", { id: STYLE_ID, rel: "stylesheet", href: "css/appearance_editor.css", onload: resolve, onerror: resolve }));
  });
}

/** Everything the editor needs, once: its style, the looks, its texts and the engine's copy of the look. */
async function prepare() {
  const client = appearanceClient();
  await Promise.all([loadStyle(), ensureStyle(), loadPageCatalog("appearance"),
    client ? startSync(client).catch(() => null) : Promise.resolve(null)]);
}

// --------------------------------------------------------------------------------------------------- fonts

/** The families of a CSS font list, in order, without the generic ones. @param {string} stack */
export function familiesOf(stack) {
  return String(stack || "").split(",").map((name) => name.trim().replace(/^["']|["']$/g, ""))
    .filter((name) => name && !GENERIC.has(name.toLowerCase()) && !name.startsWith("var("));
}

/**
 * The first family of the list this computer has, by measuring a text against the generic fonts (no permission, no
 * download); null when none is found or the browser cannot measure.
 * @param {string[]} families
 */
export function firstInstalled(families) {
  const context = /** @type {CanvasRenderingContext2D|null} */ (document.createElement("canvas").getContext?.("2d") || null);
  if (!context) return null;
  const text = "mmmmmmmmmmlliI10OQ@#";
  const width = (font) => { context.font = font; return context.measureText(text).width; };
  for (const family of families) {
    for (const base of ["monospace", "serif", "sans-serif"]) {
      if (width(`32px "${family}", ${base}`) !== width(`32px ${base}`)) return family;
    }
  }
  return null;
}

/** What a font choice says: the family found, or that the system's font stands in. @param {string} value */
function fontNote(value) {
  if (value === "system" || value === "typewriter") return null;
  const note = el("small.look-note");
  requestAnimationFrame(() => {
    const probe = note.parentElement?.querySelector?.("[data-font-preview]");   // the sample beside it
    const stack = probe ? getComputedStyle(probe).getPropertyValue("--font-sans") : "";
    const found = firstInstalled(familiesOf(stack));
    note.textContent = found ? t("on this computer: {font}", { font: found }) : t("not on this computer: the system's font is used");
  });
  return note;
}

// ------------------------------------------------------------------------------------------------- editor

/** The motion switch: reduced (no animations or transitions); says when the system already asks for it. */
function motionSwitch() {
  const box = el("input", { type: "checkbox", checked: appearanceOf(appState.get("preferences")).motion === "reduce" });
  box.addEventListener("change", () => appState.setPreference("motion", /** @type {HTMLInputElement} */ (box).checked ? "reduce" : "system"));
  const asked = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  return el("div.look-group", {}, [
    el("label.checkbox-row", {}, [box, t("Reduce motion: no animations and no transitions")]),
    asked ? el("small.look-note", { text: t("This computer already asks for less motion: it is reduced anyway.") }) : null,
  ]);
}

/** The porthole frame: the work area seen through the space station's window or plain (the default). */
function frameSwitch() {
  const box = /** @type {HTMLInputElement} */ (el("input", { type: "checkbox",
    checked: appearanceOf(appState.get("preferences")).frame === "porthole" }));
  box.addEventListener("change", () => appState.setPreference("frame", box.checked ? "porthole" : "none"));
  appState.on("preferences", (preferences) => { if (box.isConnected) box.checked = appearanceOf(preferences).frame === "porthole"; });
  return el("div.look-group.look-frame", {}, [
    el("label.checkbox-row", {}, [box, t("Porthole: the chat framed by the space station's window")]),
    el("small.look-note", { text: t("Off: the chat area keeps a plain edge.") }),
  ]);
}

/** The live activity line: a playful word while CarlEgid thinks (the default), or the plain "Thinking…". */
function statusWordsSwitch() {
  const playful = (preferences) => appearanceOf(preferences).statusWords === "playful";
  const box = /** @type {HTMLInputElement} */ (el("input", { type: "checkbox", checked: playful(appState.get("preferences")) }));
  box.addEventListener("change", () => appState.setPreference("statusWords", box.checked ? "playful" : "plain"));
  appState.on("preferences", (preferences) => { if (box.isConnected) box.checked = playful(preferences); });
  return el("div.look-group.look-status-words", {}, [el("label.checkbox-row", {}, [box, t("Playful words while thinking")])]);
}

/** The wallpapers, their strength and the user's own picture. */
function wallpaperPart(hasPicture) {
  const part = el("div.look-wallpaper");
  const render = (has) => {
    const tiles = choiceGroup("wallpaper", { layout: "tiles" });
    const strength = choiceGroup("wallpaperStrength");
    const moment = choiceGroup("earthTime");         // only for the Earth from orbit
    const showMoment = (preferences) => { moment.element.hidden = appearanceOf(preferences).wallpaper !== "earth"; };
    showMoment(appState.get("preferences"));
    appState.on("preferences", (preferences) => { if (moment.element.isConnected) showMoment(preferences); });
    part.replaceChildren(tiles.element, pictureControls(has, render), strength.element, moment.element,
      el("small.look-note", { text: t("The chat, the top bar and the notes keep a backing, so their text stays readable on any wallpaper.") }));
  };
  render(hasPicture);
  return part;
}

/**
 * Renders the editor into a container (Settings > Appearance, a dialog, the first start's step).
 * @param {HTMLElement} container @param {{compact?: boolean}} [options]  compact: theme, accent and wallpaper only
 */
export async function renderAppearanceEditor(container, { compact = false } = {}) {
  await prepare();
  const view = await (appearanceClient() ? startSync(appearanceClient()).catch(() => null) : null);
  const editor = el(`div.look-editor${compact ? ".compact" : ""}`);
  const parts = [choiceGroup("theme", { layout: "cards" }).element];
  if (!compact) parts.push(choiceGroup("contrast").element);
  parts.push(choiceGroup("accent", { layout: "swatches" }).element);
  if (!compact) {
    parts.push(choiceGroup("font", { layout: "list", note: fontNote }).element, choiceGroup("textSize").element, motionSwitch(), statusWordsSwitch());
  }
  parts.push(wallpaperPart(Boolean(view?.picture)), frameSwitch());
  if (!compact) {
    parts.push(el("button.button", { type: "button", text: t("Back to the usual look"), onclick: () => {
      for (const key of APPEARANCE_KEYS) appState.setPreference(key, DEFAULTS[key]);
    } }));
  }
  editor.append(...parts);
  container.append(editor);
  followPreferences(editor);
  return editor;
}

/** The user menu's Appearance: the whole editor in a dialog. */
export async function openAppearanceDialog() {
  await prepare();
  const { body } = openDialog(/** @type {any} */ ({ title: t("Appearance"), wide: true }));
  await renderAppearanceEditor(body);
}

/**
 * The short appearance step of the first start (and Settings > Appearance > Show the welcome step again): theme,
 * accent colour and wallpaper; "Not now" or closing it skips it, and it does not come back by itself.
 * @param {{again?: boolean}} [options]
 */
export async function openAppearanceStep({ again = false } = {}) {
  await prepare();
  let marked = false;
  const seen = () => { if (!marked) { marked = true; markWelcomed(); } };
  const { body, footer, close } = openDialog(/** @type {any} */ ({ title: t("Make CarlEgid yours"), wide: true, onClose: seen }));
  body.append(el("p.muted", { text: t("Choose a theme, an accent colour and a wallpaper: each shows at once. Contrast, font, text size and motion are in Settings > Appearance, where all of it can be changed later.") }));
  await renderAppearanceEditor(body, { compact: true });
  footer.append(
    el("button.button", { type: "button", text: again ? t("Close") : t("Not now"), onclick: () => close() }),
    el("button.button.primary", { type: "button", text: t("Done"), onclick: () => close() }),
  );
}

// @ts-check
/**
 * The names of the appearance choices (UNS-20) and the radio groups the editor builds from them
 * (appearance_editor.js). The values themselves are state/appearance.js CHOICES.
 */

import { mark, t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { CHOICES, DEFAULTS, appearanceOf } from "../state/appearance.js";
import { el } from "../utils/dom.js";

export const LABELS = {
  theme: { system: mark("Same as the system"), light: mark("Light"), dark: mark("Dark") },
  contrast: { system: mark("Same as the system"), standard: mark("Standard"), more: mark("High (WCAG AAA)") },
  accent: { terracotta: mark("Terracotta"), ocean: mark("Ocean"), forest: mark("Forest"), violet: mark("Violet"),
    rose: mark("Rose"), amber: mark("Amber"), graphite: mark("Graphite") },
  font: { system: mark("The system's"), classic: mark("Classic"), humanist: mark("Humanist"), book: mark("Book"),
    rounded: mark("Rounded"), legible: mark("Hyperlegible"), dyslexic: mark("For dyslexia"), typewriter: mark("Typewriter") },
  textSize: { small: mark("Small"), normal: mark("Normal"), large: mark("Large"), larger: mark("Larger"), largest: mark("Largest") },
  wallpaper: { none: mark("No wallpaper"), dawn: mark("Dawn"), aurora: mark("Aurora"), dunes: mark("Dunes"),
    blueprint: mark("Blueprint"), dots: mark("Dots"), waves: mark("Waves"), grain: mark("Paper grain"),
    earth: mark("Earth from orbit"), picture: mark("Your picture") },
  wallpaperStrength: { faint: mark("Faint"), soft: mark("Soft"), vivid: mark("Vivid") },
  earthTime: { real: mark("Real orbit"), day: mark("Always day"), night: mark("Always night") },
};
export const TITLES = {
  theme: mark("Theme"), contrast: mark("Contrast"), accent: mark("Accent colour"), font: mark("Font"),
  textSize: mark("Reading text size"), wallpaper: mark("Wallpaper"), wallpaperStrength: mark("Wallpaper strength"),
  earthTime: mark("Moment of the orbit"),
};
// The accent of each choice in the dark and the light scheme (css/appearance.css), for its swatch
export const SWATCHES = {
  terracotta: ["#d9825b", "#ae5630"], ocean: ["#6fa8e8", "#2f62b0"], forest: ["#6db57b", "#2c733b"],
  violet: ["#b296ea", "#6a4bb5"], rose: ["#e8869f", "#ab3a5f"], amber: ["#d6a43c", "#835c00"],
  graphite: ["#bdb7ac", "#57524a"],
};
const TEXT_PX = { small: 14, normal: 15, large: 17, larger: 19, largest: 22 };

let groups = 0;

/** What the choice shows besides its name. @param {string} key @param {string} value */
function sample(key, value) {
  const light = document.documentElement.getAttribute?.("data-scheme") === "light";
  if (key === "theme") return el("span.look-theme-sample", { "data-sample": value, "aria-hidden": "true" }, [el("i"), el("i"), el("i")]);
  if (key === "accent") {
    return el("span.look-swatch", { style: `background:${SWATCHES[value][light ? 1 : 0]}`, "aria-hidden": "true" });
  }
  if (key === "font") return el("span.look-font-sample", { "data-font-preview": value, "aria-hidden": "true", text: "Aa" });
  if (key === "textSize") return el("span.look-size-sample", { style: `font-size:${TEXT_PX[value]}px`, "aria-hidden": "true", text: "Aa" });
  if (key === "wallpaper") return el("span.look-tile", { "data-wallpaper-tile": value, "aria-hidden": "true" });
  return null;
}

/**
 * One choice as a group of radio buttons; picking one saves the preference (applied at once by state/appearance.js).
 * @param {keyof typeof CHOICES} key @param {{values?: string[], note?: (value: string) => any, layout?: string}} [options]
 */
export function choiceGroup(key, options = {}) {
  groups += 1;
  const name = `look-${key}-${groups}`;
  const current = appearanceOf(appState.get("preferences"))[key];
  const values = options.values || CHOICES[key];
  const inputs = values.map((value) => el("input", { type: "radio", name, value, checked: value === current }));
  const rows = values.map((value, index) => {
    inputs[index].addEventListener("change", () => { if (inputs[index].checked) appState.setPreference(key, value); });
    const note = options.note ? options.note(value) : null;
    return el(`label.look-choice${value === DEFAULTS[key] ? ".look-default" : ""}`, { "data-value": value }, [
      inputs[index], sample(key, value), el("span.look-choice-name", { text: t(LABELS[key][value]) }), note,
    ]);
  });
  const group = el(`fieldset.look-group.look-${options.layout || "row"}`, { "data-key": key }, [
    el("legend", { text: t(TITLES[key]) }), ...rows]);
  return { element: group, inputs };
}

/**
 * Keeps the groups' radio buttons in step with the preferences changed elsewhere (the user menu, another tab's sync).
 * @param {HTMLElement} container
 */
export function followPreferences(container) {
  appState.on("preferences", (preferences) => {
    if (container.isConnected === false) return;
    const look = appearanceOf(preferences);
    for (const group of container.querySelectorAll("fieldset.look-group")) {
      const key = group.getAttribute("data-key") || "";
      for (const input of group.querySelectorAll("input[type=radio]")) {
        /** @type {HTMLInputElement} */ (input).checked = /** @type {HTMLInputElement} */ (input).value === look[key];
      }
    }
  });
}

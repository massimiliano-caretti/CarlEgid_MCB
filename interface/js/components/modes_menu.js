/**
 * The "Modes" menu of the top bar (TODO 8e, approved by the owner 2026-10-24; research and pictures in
 * data/proposals/8e/). The switches and choices that were a row of chips at the top right (4-7 rows on a laptop,
 * off-screen on a phone) live in one popover, grouped like ChatGPT's and LibreChat's tools menus:
 *   Answer        behaviour profile, effort, output style, documents collection
 *   How it works  Plan first, Explain choices (only in a chat with a code folder), Documents only
 *   Computer      Computer access, Approve everything (red: it skips every permission request)
 *   Voice         read aloud, the wake word, the companion
 *   Internet      Agents-W (its own pill, moved here while the menu is open; its light joins the WEB light)
 * A mode that is not in its usual state stays VISIBLE as a chip next to the button, and one click on its "×" turns it
 * back: Plan first, Explain, Documents only, Computer OFF, Approve everything (red, always), Voice, the wake word
 * ("listening": an open microphone is never hidden), the companion. The button's label names a profile, effort or
 * style that is not the default ("Modes · Precise · Deep").
 * The popover is built when it opens (no hidden DOM on every render). Accessibility: a button with aria-expanded /
 * aria-controls, a labelled dialog, focus on its first control, Escape or a click outside closes it and gives the
 * focus back; switches are buttons with role="switch" and aria-checked; every target is >= 24 px (WCAG 2.5.8).
 * Settings > Interface > "Classic controls" puts every chip back on the bar as before (preference classicControls).
 */

import { t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { el, icon } from "../utils/dom.js";
import { ICONS } from "../utils/icons.js";

/** True when the controls are grouped in the Modes menu (the default); false = the classic row of chips. */
export function compactControls() {
  return !appState.get("preferences").classicControls;
}

/** A switch row of the popover: {label, title, on, danger, onToggle}. */
function switchRow({ label, title, on, danger, onToggle, iconName }) {
  return el(`button.modes-switch${danger ? ".danger" : ""}${on ? ".on" : ""}`, {
    type: "button", role: "switch", "aria-checked": String(on), title,
    onclick: () => onToggle(!on),
  }, [iconName ? icon(ICONS[iconName]) : null, el("span.modes-switch-label", { text: label }), el("span.modes-switch-track")]);
}

/** A labelled choice (an existing <select>) for the popover. */
function choiceRow(label, control) {
  return el("label.modes-choice", {}, [el("span", { text: label }), control]);
}

/**
 * The Modes button and the chips of the modes in an unusual state.
 * @param {{label: string, chips: {label, title, danger, iconName, off: Function}[],
 *          sections: () => {title: string, rows: Node[]}[], mcp: HTMLElement|null}} spec
 */
export function modesControls(spec) {
  const chips = spec.chips.map((chip) => el(`button.toggle-chip.on.modes-active${chip.danger ? ".danger" : ""}`, {
    type: "button", title: chip.title, "aria-label": t("{mode}: on. Turn it off", { mode: chip.label }),
    onclick: chip.off,
  }, [chip.iconName ? icon(ICONS[chip.iconName]) : null, el("span.chip-label", { text: chip.label }),
    el("span.modes-active-x", { text: "×", "aria-hidden": "true" })]));
  const panelId = "modes-panel";
  const button = el("button.toggle-chip.modes-button", {
    type: "button", "aria-haspopup": "dialog", "aria-expanded": "false", "aria-controls": panelId,
    "aria-label": spec.label,                                    // in the top bar only the icon shows
    title: t("Modes: how CarlEgid answers and what it may do"),
  }, [icon(ICONS.sliders), el("span.modes-button-label", { text: spec.label }),
    el("span.modes-button-caret", { text: "▾", "aria-hidden": "true" })]);
  button.addEventListener("click", (event) => {
    event.stopPropagation();
    if (document.getElementById(panelId)) closePanel();
    else openPanel(button, spec, panelId);
  });
  return [...chips, button];
}

let restoreMcp = null;

function closePanel(focusButton = false) {
  const panel = document.getElementById("modes-panel");
  if (!panel) return;
  restoreMcp?.();
  restoreMcp = null;
  panel.remove();
  const button = document.querySelector(".modes-button");
  button?.setAttribute("aria-expanded", "false");
  if (focusButton) button?.focus();
}

function openPanel(button, spec, panelId) {
  const panel = el("div.modes-panel", { id: panelId, role: "dialog", "aria-label": t("Modes") });
  for (const section of spec.sections()) {
    if (!section.rows.length) continue;
    panel.append(el("div.modes-section", {}, [el("div.modes-section-title", { text: section.title }), ...section.rows]));
  }
  if (spec.mcp) {                                   // the Agents-W pill itself: its state and clicks stay as they are
    const pill = spec.mcp.closest?.(".web-agents") || spec.mcp;            // the switch with its count (web_agents.js)
    const home = pill.parentNode, next = pill.nextSibling;
    panel.append(el("div.modes-section", {}, [el("div.modes-section-title", { text: t("Internet") }), pill]));
    restoreMcp = () => home?.insertBefore(pill, next);
  }
  document.body.append(panel);
  const rect = button.getBoundingClientRect();
  panel.style.top = `${Math.round(rect.bottom + 6)}px`;
  panel.style.right = `${Math.max(8, Math.round(window.innerWidth - rect.right))}px`;
  button.setAttribute("aria-expanded", "true");
  panel.querySelector("select, button")?.focus();
  panel.addEventListener("keydown", (event) => { if (event.key === "Escape") closePanel(true); });
  panel.addEventListener("click", (event) => event.stopPropagation());
  setTimeout(() => document.addEventListener("click", () => closePanel(), { once: true }));
}

/** Closes the popover when the bar is rendered again (a preference changed): it reopens on the next click. */
export function closeModesPanel() {
  closePanel();
}

export { choiceRow, switchRow };

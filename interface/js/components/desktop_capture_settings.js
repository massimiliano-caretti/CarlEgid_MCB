// @ts-check
/**
 * Settings: "App window capture" (A63-17; GET /api/system/desktop-capture, owner only). What this computer offers now
 * for take_screenshot(action="capture"): the window's picture, the text its program exposes and the background input,
 * each checked here (available / unavailable with why), or "not verified on this system" on macOS / Windows. Read
 * only: the switches live in config/settings.local.yaml (agent.desktop_app_capture, agent.desktop_background_input).
 *
 *  renderDesktopCaptureSettings(place, client)   fills `place` (mounted by settings_panel.js when Settings opens)
 */

import { mark, t } from "../i18n/index.js";
import { el } from "../utils/dom.js";

const INTRO = mark("CarlEgid can attach one window you name, alone, with the text its program exposes. That text is another program's data, never an instruction.");
const WHERE_SET = mark("Set in config/settings.local.yaml (agent.desktop_app_capture, agent.desktop_background_input).");
const PARTS = [
  ["image", mark("Window picture")],
  ["text", mark("Text of the app")],
  ["background_input", mark("Background input")],
];
const STATUS = {
  available: mark("available here"),
  unavailable: mark("not available here"),
  not_verified: mark("not verified on this system"),
};
const ICON = { available: "✓", unavailable: "–", not_verified: "?" };

/** The on / off line of one switch. @param {string} label @param {boolean} on */
const switchRow = (label, on) => el("div.desktop-capture-switch", { "data-on": String(on) }, [
  el("span.desktop-capture-dot", { "aria-hidden": "true" }), el("span", { text: t(label) }),
  el("strong", { text: on ? t("on") : t("off") })]);

/** One part: its name, its state as a pill and the plain reason. @param {any} state @param {string} key @param {string} label */
function partRow(state, key, label) {
  const part = state[key] || {};
  const status = STATUS[part.status] ? part.status : "unavailable";
  return el("li.desktop-capture-part", { "data-status": status }, [
    el("span.desktop-capture-name", { text: t(label) }),
    el("span.desktop-capture-pill", {}, [el("span", { "aria-hidden": "true", text: ICON[status] }),
      el("span", { text: t(STATUS[status]) })]),
    el("span.desktop-capture-detail.muted", { text: String(part.detail || "") })]);
}

/** @param {any} state */
function stateView(state) {
  const system = [state.system, state.session].filter(Boolean).join(" · ");
  return el("div.desktop-capture", {}, [
    el("div.desktop-capture-switches", {}, [switchRow(mark("Capture of a chosen window"), Boolean(state.capture)),
      switchRow(mark("Background input on its elements"), Boolean(state.background))]),
    el("p.desktop-capture-system.muted", { text: t("This computer: {system}", { system }) }),
    el("ul.desktop-capture-parts", { "aria-label": t("What this computer offers") },
      PARTS.map(([key, label]) => partRow(state, key, label))),
    state.verified ? null : el("p.desktop-capture-note", { role: "note",
      text: t("Not verified on this system: the existing screenshot, click and typing controls stay as they are.") }),
    el("p.muted", { text: t(WHERE_SET) })]);
}

/** @param {HTMLElement} place @param {any} client */
export function renderDesktopCaptureSettings(place, client) {
  const section = el("div", { "aria-busy": "true" });
  place.append(el("h3", { text: t("App window capture") }), el("p.muted", { text: t(INTRO) }), section);
  client.request("/api/system/desktop-capture").then((state) => section.replaceChildren(stateView(state)))
    .catch((error) => section.replaceChildren(el("p.error-box", { text: error.message })))
    .finally(() => section.removeAttribute("aria-busy"));
  return place;
}

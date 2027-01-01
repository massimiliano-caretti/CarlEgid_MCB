// @ts-check
/**
 * The browser pane's pure parts (UNS-26, browser_pane.js draws them): no DOM, no engine, so node tests read them.
 *
 *   mergeState(view, data)      a stream event folded into the pane's view (state, step, frame, closed)
 *   notesOf(view)               the lines under the address bar: why nothing runs, who holds the page, the WEB button,
 *                               a temporary chat, the detection's note (Playwright's own build missing...)
 *   whoDid(step, assistant)     "CarlEgid", "You" or "Your browser"
 *   pointerFraction(x, y, box)  a click on the picture as fractions of it (what the engine maps on the page)
 *   keyInput(event)             a key typed on the held page: {kind: "key"} for Enter, Tab..., {kind: "text"} for a
 *                               character, null for what the pane leaves to the browser (shortcuts with Ctrl / Cmd)
 *   openable(url)               an http(s) page the user's own browser can open
 */

import { t } from "../i18n/index.js";

export const KEYS = { Enter: "Enter", Tab: "Tab", Escape: "Escape", Backspace: "Backspace", Delete: "Delete",
  ArrowUp: "ArrowUp", ArrowDown: "ArrowDown", ArrowLeft: "ArrowLeft", ArrowRight: "ArrowRight", PageUp: "PageUp",
  PageDown: "PageDown", Home: "Home", End: "End" };
export const MAX_STEPS = 40;

/** The view before the engine answers. @returns {Record<string, any>} */
export function emptyView() {
  return { open: false, held: false, url: "", title: "", enabled: true, available: true, reason: "", note: "",
    web_blocked: false, temporary: false, steps: [], current: null };
}

/**
 * @param {Record<string, any>} view
 * @param {string} kind
 * @param {Record<string, any>} data
 */
export function mergeState(view, kind, data) {
  if (kind === "state") return { ...view, ...data, steps: Array.isArray(data.steps) ? data.steps : view.steps };
  if (kind === "step") {
    const steps = [...view.steps.filter((step) => step.n !== data.n), data].slice(-MAX_STEPS);
    return { ...view, open: view.open || data.by !== "user_browser", steps, url: data.url || view.url };
  }
  if (kind === "frame") {
    const steps = data.step ? view.steps.map((step) => (step.n === data.step ? { ...step, frame: data.id, url: data.url || step.url,
      title: data.title || step.title } : step)) : view.steps;
    const { image, ...current } = data;
    return { ...view, open: true, steps, current, url: data.url || view.url, title: data.title || view.title };
  }
  if (kind === "closed") return { ...view, open: false, held: false, steps: [], current: null, url: "", title: "" };
  return view;
}

/** @param {Record<string, any>} view @returns {{text: string, tone: string}[]} */
export function notesOf(view) {
  const notes = [];
  if (view.enabled === false) notes.push({ text: t("The browser agent is turned off (settings: browser_agent.enabled)"), tone: "warn" });
  else if (view.available === false) notes.push({ text: t("The browser cannot start on this computer: {reason}", { reason: view.reason || "" }), tone: "warn" });
  if (view.web_blocked) notes.push({ text: t("The WEB button is red: pages on the Internet are not opened."), tone: "warn" });
  if (view.held) notes.push({ text: t("You hold the page: CarlEgid waits. Click, type or scroll on the picture."), tone: "held" });
  else if (view.open) notes.push({ text: t("CarlEgid's browser, live: you watch it, nothing is changed from here."), tone: "" });
  else if (view.enabled !== false && view.available !== false) {
    notes.push({ text: t("No browser is open in this chat. Write an address to open one, or ask CarlEgid to browse."), tone: "" });
  }
  if (view.temporary) notes.push({ text: t("Temporary chat: the pictures stay in memory only and the browser's files in this chat's temporary folder."), tone: "" });
  if (view.note) notes.push({ text: view.note, tone: "muted" });
  return notes;
}

/** @param {{by?: string}} step @param {string} assistant */
export function whoDid(step, assistant) {
  if (step.by === "user") return t("You");
  if (step.by === "user_browser") return t("Your browser");
  return assistant || "CarlEgid";
}

/** "14:05:09" of a step's time (seconds since 1970). */
export function stepTime(at) {
  const date = new Date(Number(at) * 1000);
  if (Number.isNaN(date.getTime())) return "";
  const pad = (n) => String(n).padStart(2, "0");
  return `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
}

/**
 * @param {number} x @param {number} y
 * @param {{left: number, top: number, width: number, height: number}} box
 * @returns {{x: number, y: number} | null}
 */
export function pointerFraction(x, y, box) {
  if (!box || !(box.width > 0) || !(box.height > 0)) return null;
  const fx = (x - box.left) / box.width;
  const fy = (y - box.top) / box.height;
  if (fx < 0 || fx > 1 || fy < 0 || fy > 1) return null;
  return { x: Math.round(fx * 1000) / 1000, y: Math.round(fy * 1000) / 1000 };
}

/** @param {{key?: string, ctrlKey?: boolean, metaKey?: boolean, altKey?: boolean, shiftKey?: boolean}} event */
export function keyInput(event) {
  if (!event || event.ctrlKey || event.metaKey || event.altKey) return null;
  const key = String(event.key || "");
  if (key === "Tab" && event.shiftKey) return { kind: "key", key: "Shift+Tab" };
  if (KEYS[key]) return { kind: "key", key: KEYS[key] };
  if (key === " ") return { kind: "text", text: " " };
  if ([...key].length === 1) return { kind: "text", text: key };
  return null;
}

/** @param {string} url */
export function openable(url) {
  return /^https?:\/\//i.test(String(url || ""));
}

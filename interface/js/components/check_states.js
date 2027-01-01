// @ts-check
/**
 * The ok / watch / bad states of a check, shown the same way wherever one appears: Settings > Models > llama.cpp (the
 * GPU cards, the build for this card), the model guide (the build of a first start) and Settings > Integrations (the
 * connection check of a coding client). Always an icon AND a word, never a colour alone, on the app's tokens
 * (css/check_states.css, loaded on first use, light and dark, still under reduced motion). No words of its own: the
 * callers pass their translated texts.
 */

import { el } from "../utils/dom.js";

const STYLE_ID = "check-states-style";
const ICONS = { ok: "✓", watch: "!", bad: "✕", off: "–", busy: "…" };

/** The stylesheet, once. @returns {Promise<void>} */
export function loadCheckStyle() {
  if (document.getElementById(STYLE_ID)) return Promise.resolve();
  return new Promise((resolve) => {
    document.head.append(el("link", { id: STYLE_ID, rel: "stylesheet", href: "css/check_states.css",
      onload: () => resolve(), onerror: () => resolve() }));
  });
}

/**
 * A state as a small badge: its icon (hidden from screen readers) and its word.
 * @param {string} state ok | watch | bad | off | busy
 * @param {string} word
 */
export function stateBadge(state, word) {
  return el(`span.check-state.state-${state}`, {}, [
    el("span.check-icon", { "aria-hidden": "true", text: ICONS[state] || "" }), el("span", { text: word })]);
}

/**
 * The verdict first, in one sentence, announced to screen readers when it changes.
 * @param {string} state @param {string} word @param {string} sentence
 */
export function verdictLine(state, word, sentence) {
  return el(`p.check-verdict.state-${state}`, { role: "status", "aria-live": "polite" },
    [stateBadge(state, word), el("span.check-sentence", { text: sentence })]);
}

/**
 * One row of a check list: the state, what was checked, the detail under it and a figure on the right.
 * @param {{state: string, word: string, title: string, detail?: string, figure?: string}} row
 */
export function checkRow({ state, word, title, detail = "", figure = "" }) {
  return el(`li.check-row.state-${state}`, {}, [stateBadge(state, word), el("span.check-title", { text: title }),
    el("span.check-figure", { text: figure }), detail ? el("span.check-detail", { text: detail }) : ""]);
}

/**
 * A share as a bar (0-1; null = unknown: an empty bar), labelled for screen readers.
 * @param {number | null} share @param {string} label
 */
export function shareBar(share, label) {
  const known = share !== null && Number.isFinite(share);
  const percent = known ? Math.max(0, Math.min(100, Math.round(/** @type {number} */ (share) * 100))) : 0;
  return el("span.check-meter", { role: "meter", "aria-label": label, "aria-valuemin": "0", "aria-valuemax": "100",
    ...(known ? { "aria-valuenow": String(percent) } : {}) }, [el("span", { style: `width:${percent}%` })]);
}

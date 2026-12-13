// @ts-check
/**
 * The live notices of an artifact's page (engine/assistant/artifacts/runtime/bridge_live.py), cut to what the viewer
 * uses before they leave the runtime bridge (artifact_bridge.js): their values are the page's, never trusted, never
 * markup (the viewer shows them as text only).
 *
 *   "morphed"  {version, ok, reason}                      the page changed itself in place (or why not)
 *   "pick"     {selector, id, tag, html, text} | {cancel}  the element picked in the "Select an element" mode
 */

export const LIVE_NOTICES = Object.freeze(["morphed", "pick"]);
export const MAX_SELECTOR_CHARS = 400;
export const MAX_HTML_CHARS = 1500;
export const MAX_TEXT_CHARS = 300;

/** @param {any} value @param {number} limit */
function text(value, limit) {
  return typeof value === "string" ? value.slice(0, limit) : "";
}

/**
 * @param {string} method
 * @param {Record<string, any>} params
 * @returns {Record<string, any>}
 */
export function liveParams(method, params) {
  const given = params && typeof params === "object" ? params : {};
  if (method === "morphed") {
    return { version: Number.isInteger(given.version) ? given.version : 0, ok: given.ok === true, reason: text(given.reason, 200) };
  }
  if (given.cancel === true) return { cancel: true };
  const tag = text(given.tag, 40).toLowerCase();
  return { selector: text(given.selector, MAX_SELECTOR_CHARS), id: text(given.id, 200), tag: /^[a-z][a-z0-9-]*$/.test(tag) ? tag : "",
           html: text(given.html, MAX_HTML_CHARS), text: text(given.text, MAX_TEXT_CHARS) };
}

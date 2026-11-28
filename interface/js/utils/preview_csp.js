/**
 * HTML previews without the network (interface.html_preview_network off, the default): the canvas result is written
 * into its sandboxed frame with a Content-Security-Policy <meta> as the very first element, so a page written by the
 * model cannot load or send anything (a fetch() or an <img src="https://..."> carrying the chat's data out). Its
 * inline scripts and styles, data: and blob: images still work. A policy cannot be loosened by a later one in the
 * same page: a <meta> written by the page itself only adds restrictions.
 */

export const OFFLINE_PREVIEW_CSP = [
  "default-src 'none'",
  "script-src 'unsafe-inline' 'unsafe-eval' data: blob:",
  "style-src 'unsafe-inline' data:",
  "img-src data: blob:",
  "media-src data: blob:",
  "font-src data:",
  "connect-src 'none'",
  "form-action 'none'",
].join("; ");

const META = `<meta http-equiv="Content-Security-Policy" content="${OFFLINE_PREVIEW_CSP}">`;
const DOCTYPE = /^\s*<!doctype[^>]*>/i;

/** The document to show: unchanged when the network is allowed, otherwise with the policy before any other content. */
export function previewDocument(code, allowNetwork) {
  const text = String(code ?? "");
  if (allowNetwork) return text;
  const doctype = text.match(DOCTYPE);
  // after the doctype (standards mode is kept), before everything else: no script or resource precedes the policy
  return doctype ? `${doctype[0]}${META}${text.slice(doctype[0].length)}` : `${META}${text}`;
}

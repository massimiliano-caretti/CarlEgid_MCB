// @ts-check
/**
 * The enabled theme mod (RG-9, GET /api/interface-mods, owner only, interface.mods): its design tokens become one
 * <style> of :root custom properties, read when the browser is idle after start-up (appearance_sync.js).
 * The chat bar is never changed by a mod: the same <style> gives the message box's area (.composer-area) the values
 * every token of the page had before the mod (the derived --cmp-*, --art-* included) and the text colour and font it
 * inherited, so the box keeps its look; a change of theme or contrast (data-theme, data-scheme, data-contrast,
 * data-accent on <html>) draws it again.
 *
 *  applyModTheme(tokens)   tokens {"--bg-app": "#000000", ...} or null (the mod's style removed)
 *  loadModTheme(client)    reads the enabled theme and applies it
 *  previewStyle(tokens)    the same tokens as an inline style, for a preview card (never on the page itself)
 */

const STYLE_ID = "interface-mod-theme";
const PINNED = ".composer-area";
const WATCHED = ["data-theme", "data-scheme", "data-contrast", "data-accent"];
const INHERITED = ["color", "font-family", "font-size", "line-height", "letter-spacing"];   // reach the box from above
const NAME = /^--[a-z0-9-]{1,60}$/;
const VALUE = /^[^;{}<>\\]{1,200}$/;
const PAGE_VALUE = /^[^;{}<>\\]{1,2000}$/;            // the page's own values, read back to pin them

/** @type {Record<string, string> | null} */
let current = null;
/** @type {MutationObserver | null} */
let watcher = null;

/** Only well-formed tokens (the engine checked them already; this is a second guard). @param {any} tokens */
function clean(tokens) {
  /** @type {[string, string][]} */
  const pairs = [];
  for (const [name, value] of Object.entries(tokens || {})) {
    if (NAME.test(name) && typeof value === "string" && VALUE.test(value) && !/url\s*\(/i.test(value)) {
      pairs.push([name, value]);
    }
  }
  return pairs;
}

/** Every token of the page: the custom properties of the :root rules (inside @media too). Derived ones (--cmp-*,
 * --art-*...) are computed on :root from the mod's values, so the chat bar needs them all back. */
function pageTokens() {
  const names = new Set();
  /** @param {CSSRuleList | null | undefined} rules */
  const walk = (rules) => {
    for (const rule of Array.from(rules || [])) {
      const grouped = /** @type {CSSGroupingRule} */ (rule).cssRules;
      if (grouped && !(/** @type {CSSStyleRule} */ (rule).style)) { walk(grouped); continue; }
      const style = /** @type {CSSStyleRule} */ (rule).style;
      if (!style || !/:root/.test(/** @type {CSSStyleRule} */ (rule).selectorText || "")) continue;
      for (const name of Array.from(style)) if (name.startsWith("--")) names.add(name);
    }
  };
  for (const sheet of Array.from(document.styleSheets)) {
    if (/** @type {HTMLElement | null} */ (sheet.ownerNode)?.id === STYLE_ID) continue;
    try { walk(sheet.cssRules); } catch (_) { /* another origin's sheet: not ours */ }
  }
  return [...names];
}

function draw() {
  document.getElementById(STYLE_ID)?.remove();
  const pairs = clean(current);
  if (!pairs.length) return;
  const before = getComputedStyle(document.documentElement);
  const pinned = [...new Set([...pairs.map(([name]) => name), ...pageTokens()])]
    .map((name) => [name, before.getPropertyValue(name).trim()])
    .filter(([, value]) => value && PAGE_VALUE.test(value) && !/url\s*\(/i.test(value));   // a mod never sets url()
  const area = document.querySelector(PINNED);
  if (area) {
    const own = getComputedStyle(area);
    for (const name of INHERITED) pinned.push([name, own.getPropertyValue(name).trim()]);
  }
  const style = document.createElement("style");
  style.id = STYLE_ID;
  style.textContent = `:root {\n${pairs.map(([n, v]) => `  ${n}: ${v};`).join("\n")}\n}\n`
    + `${PINNED} {\n${pinned.map(([n, v]) => `  ${n}: ${v};`).join("\n")}\n}\n`;
  document.head.append(style);
}

/** @param {Record<string, string> | null} tokens */
export function applyModTheme(tokens) {
  current = tokens && Object.keys(tokens).length ? tokens : null;
  draw();
  if (current && !watcher) {
    watcher = new MutationObserver(() => draw());
    watcher.observe(document.documentElement, { attributes: true, attributeFilter: WATCHED });
  } else if (!current && watcher) {
    watcher.disconnect();
    watcher = null;
  }
}

/** @param {{request: (path: string, options?: any) => Promise<any>}} client */
export async function loadModTheme(client) {
  try {
    const view = await client.request("/api/interface-mods");
    applyModTheme(view?.on ? view.theme : null);
  } catch (_) {
    applyModTheme(null);                       // not the owner, or an engine without it
  }
}

/** @param {Record<string, string>} tokens */
export function previewStyle(tokens) {
  return clean(tokens).map(([name, value]) => `${name}: ${value}`).join("; ");
}

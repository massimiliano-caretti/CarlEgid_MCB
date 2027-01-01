/**
 * Small utilities to build the DOM in a readable way.
 */

/**
 * Creates an element: el("button.primary#id", { onclick, title }, [children])
 * The children can be strings, nodes or arrays.
 */
export function el(selector, attributes = {}, children = []) {
  const [tagAndClasses, id] = selector.split("#");
  const [tag, ...classes] = tagAndClasses.split(".");
  const node = document.createElement(tag || "div");
  if (classes.length) node.className = classes.join(" ");
  if (id) node.id = id;
  for (const [name, value] of Object.entries(attributes || {})) {
    if (value === undefined || value === null) continue;
    if (value === false) {
      // false counts for boolean properties (e.g. spellcheck=false); otherwise the attribute is omitted
      if (typeof node[name] === "boolean") node[name] = false;
      continue;
    }
    if (name.startsWith("on") && typeof value === "function") node.addEventListener(name.slice(2), value);
    else if (name === "html") node.innerHTML = value;
    else if (name === "text") node.textContent = value;
    // "value" must be set as a property: for textareas the attribute has no effect
    else if (name === "value" || (name in node && typeof value !== "string")) node[name] = value;
    else node.setAttribute(name, value === true ? "" : value);
  }
  appendChildren(node, children);
  return node;
}

export function appendChildren(node, children) {
  for (const child of [].concat(children)) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

// Each icon's markup parsed once, then copied: parsing it at every call cost a long chat about 60 ms (PERF-7: ~8
// icons under every turn)
const parsedIcons = new Map();

/** Creates an SVG icon from its inner markup (path, circle...). */
export function icon(innerMarkup) {
  const parsed = parsedIcons.get(innerMarkup);
  if (parsed) return parsed.cloneNode(true);
  const wrapper = document.createElement("span");
  wrapper.innerHTML = `<svg viewBox="0 0 24 24">${innerMarkup}</svg>`;
  const svg = wrapper.firstElementChild;
  if (typeof svg?.cloneNode === "function" && parsedIcons.size < 500) parsedIcons.set(innerMarkup, svg.cloneNode(true));
  return svg;
}

export function clear(node) {
  while (node.firstChild) node.removeChild(node.firstChild);
  return node;
}

/** Copies text to the clipboard (with a fallback for non-secure contexts). */
export async function copyToClipboard(text) {
  try {
    await navigator.clipboard.writeText(text);
  } catch (_) {
    const area = el("textarea", { value: text, style: "position:fixed;opacity:0" });
    document.body.append(area);
    area.select();
    document.execCommand("copy");
    area.remove();
  }
}

// The object URL of a download lives a little after the click: revoked at once it cancels the download in some
// browsers, never revoked it keeps the whole file in memory until the page is closed
const DOWNLOAD_URL_LIFETIME_MS = 10000;

/** Saves a Blob as a file with the given name (the browser's download), then frees its memory. */
export function downloadBlob(blob, fileName) {
  const url = URL.createObjectURL(blob);
  const link = el("a", { href: url, download: fileName });
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), DOWNLOAD_URL_LIFETIME_MS);
}

export function formatBytes(bytes) {
  if (!bytes && bytes !== 0) return "";
  const units = ["B", "KB", "MB", "GB"];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) { value /= 1024; unit += 1; }
  return `${value.toFixed(value < 10 && unit ? 1 : 0)} ${units[unit]}`;
}

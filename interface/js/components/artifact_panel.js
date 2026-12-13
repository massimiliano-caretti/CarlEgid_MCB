/**
 * The artifact panel beside the chat (docs/ARTIFACTS.md §7): the container index.html keeps on the right of the
 * conversation (<aside id="artifact-panel">), where the viewer (artifact_viewer.js) draws an artifact while the chat
 * keeps working on its left.
 *
 *   width       dragged with the handle on its left edge (or the arrow keys on it), remembered in localStorage
 *   fullscreen  over the whole window; the focus stays inside it (Tab cycles, a focus that leaves comes back)
 *   phone       under PHONE_WIDTH the panel always covers the chat (css/artifacts.css)
 *   Escape      closes the panel's open menu, else the history / comments pane holding the focus, else leaves full
 *               screen, else (the focus in the panel) closes it; the
 *               key then goes no further (it never also stops the answer); a dialog over it keeps its own Escape
 *   region      role="region" named "Artifact panel: <title>" (the viewer's event names the artifact)
 *   shortcuts   togglePanel() (Ctrl+Shift+A: hides the panel, or opens the last artifact again) and toggleMode()
 *               (Ctrl+.: Preview / Code), wired by artifact_keys.js (listed in /help)
 *
 * One artifact at a time: opening another one first closes the one shown (its teardown runs: the runtime bridge
 * stops, the comments panel goes). Without the container (a page that has no panel) the viewer opens in a dialog.
 */

import { t } from "../i18n/index.js";
import { titleOf } from "./artifact_noun.js";
import { el } from "../utils/dom.js";
import { openDialog } from "./dialog.js";
import { closeArtifactMenus } from "./artifact_header.js";

export const PANEL_ID = "artifact-panel";
export const WIDTH_KEY = "carlegid.artifactPanelWidth";
export const PHONE_WIDTH = 768;
export const MIN_WIDTH = 340;
const MIN_CHAT_WIDTH = 320;          // what the conversation keeps beside the panel
const KEY_STEP = 32;

/** The container of index.html, or null (no panel on this page). */
export function panelElement() {
  return typeof document !== "undefined" && typeof document.getElementById === "function" ? document.getElementById(PANEL_ID) : null;
}

/** True on a phone-sized window, where the panel covers the chat. */
export function isPhone() {
  return typeof window !== "undefined" && Number(window.innerWidth) > 0 && window.innerWidth < PHONE_WIDTH;
}

/** A width kept within [MIN_WIDTH, the window less the chat's minimum]. */
export function clampWidth(width, windowWidth = (typeof window !== "undefined" && window.innerWidth) || 1280) {
  const max = Math.max(MIN_WIDTH, windowWidth - MIN_CHAT_WIDTH);
  return Math.round(Math.min(max, Math.max(MIN_WIDTH, Number(width) || 0)));
}

/** The width remembered from the last drag (null: none, or the storage is not available). */
export function storedWidth() {
  try {
    const value = Number(localStorage.getItem(WIDTH_KEY));
    return Number.isFinite(value) && value > 0 ? value : null;
  } catch (_) { return null; }
}

function storeWidth(width) {
  try { localStorage.setItem(WIDTH_KEY, String(Math.round(width))); } catch (_) { /* private window: not kept */ }
}

let current = null;           // the host shown: {close}
let last = null;              // the last artifact the panel showed: {id, client} (Ctrl+Shift+A opens it again)
const FOCUSABLE = "button:not([disabled]), [href], input, select, textarea, iframe, [tabindex]:not([tabindex='-1'])";
const VIEWER_EVENT = "carlegid:artifact-viewer";      // = artifact_bridge.js VIEWER_EVENT

if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
  window.addEventListener(VIEWER_EVENT, (event) => {
    const detail = /** @type {CustomEvent} */ (event).detail || {};
    const panel = panelElement();
    if (!detail.artifact?.id || !panel || panel.hidden) return;
    last = { id: String(detail.artifact.id), client: detail.client || last?.client || null };
    panel.setAttribute("aria-label", t("Applices panel: {title}", { title: titleOf(detail.artifact) }));
  });
}

/** The focusable elements of the panel, in order (hidden ones left out). */
function focusables(panel) {
  return [...panel.querySelectorAll(FOCUSABLE)].filter((node) => !node.closest("[hidden]") && node.getClientRects?.().length !== 0);
}

/** True while a dialog is open over the page (its own Escape and focus win). */
function dialogOpen() {
  return Boolean(document.querySelector?.(".dialog-backdrop, dialog[open]"));
}

/** The resize handle: pointer drag and the arrow keys; the width is kept when the drag ends. */
function resizeHandle(panel) {
  const handle = el("div.artifact-panel-resizer", {
    role: "separator", tabindex: "0", "aria-orientation": "vertical", "aria-label": t("Resize the Applices panel"),
    title: t("Drag to resize"),
  });
  const apply = (width) => { const value = clampWidth(width); panel.style.width = `${value}px`; return value; };
  handle.addEventListener("pointerdown", (event) => {
    if (isPhone()) return;
    event.preventDefault();
    const startX = event.clientX;
    const startWidth = panel.getBoundingClientRect?.().width || storedWidth() || MIN_WIDTH;
    let width = startWidth;
    panel.classList.add("resizing");
    const move = (moved) => { width = apply(startWidth + (startX - moved.clientX)); };
    const up = () => {
      panel.classList.remove("resizing");
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      storeWidth(width);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  });
  handle.addEventListener("keydown", (event) => {
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
    event.preventDefault();
    const now = panel.getBoundingClientRect?.().width || storedWidth() || MIN_WIDTH;
    storeWidth(apply(now + (event.key === "ArrowLeft" ? KEY_STEP : -KEY_STEP)));
  });
  return handle;
}

/**
 * The panel as the viewer's host: {body, close, docked, setFullscreen, isFullscreen}. onClose runs once, whether the
 * user closed it or another artifact took its place.
 * @param {{onClose?: () => void}} [options]
 */
export function openPanelHost({ onClose } = {}) {
  const panel = panelElement();
  if (!panel) return null;
  current?.close();
  const body = el("div.artifact-panel-body");
  panel.replaceChildren(resizeHandle(panel), body);
  panel.classList.remove("fullscreen");
  const width = storedWidth();
  panel.style.width = width && !isPhone() ? `${clampWidth(width)}px` : "";
  panel.hidden = false;
  panel.setAttribute("role", "region");
  panel.setAttribute("aria-label", t("Applices panel"));
  document.body?.classList?.add("artifact-panel-open");
  let closed = false;
  const onKey = (event) => {
    if (event.key === "Tab" && host.isFullscreen() && !dialogOpen()) {            // the focus stays in full screen
      const nodes = focusables(panel);
      if (!nodes.length) return;
      const at = nodes.indexOf(document.activeElement);
      if (event.shiftKey ? at <= 0 : at === nodes.length - 1) {
        event.preventDefault();
        nodes[event.shiftKey ? nodes.length - 1 : 0].focus();
      }
      return;
    }
    if (event.key !== "Escape" || dialogOpen()) return;
    const menu = /** @type {any} */ (document.querySelector(".artifact-menu"));
    const inside = panel.contains(document.activeElement);
    const pane = /** @type {any} */ (panel.querySelector?.(".artifact-side:not([hidden]), .artifact-comments-slot:not([hidden])"));
    if (menu) { closeArtifactMenus(); menu.anchor?.focus?.(); }
    else if (pane?.contains(document.activeElement)) pane.hidden = true;      // the pane first (artifact_access.js)
    else if (host.isFullscreen()) host.setFullscreen(false);
    else if (inside) host.close();
    else return;
    event.preventDefault();
    event.stopPropagation();                      // the chat's Escape (stop the answer) does not run too
  };
  const onFocus = (event) => {                    // a focus that left the full-screen panel comes back
    if (!host.isFullscreen() || dialogOpen() || panel.contains(/** @type {Node} */ (event.target))) return;
    if (event.target?.closest?.(".artifact-menu, .context-menu, .toast, #toast-container")) return;
    focusables(panel)[0]?.focus();
  };
  const host = {
    body, docked: true, element: panel,
    isFullscreen: () => panel.classList.contains("fullscreen"),
    setFullscreen: (on) => { if (on) panel.classList.add("fullscreen"); else panel.classList.remove("fullscreen"); return host.isFullscreen(); },
    close: () => {
      if (closed) return;
      closed = true;
      if (current === host) current = null;
      window.removeEventListener("keydown", onKey, true);
      document.removeEventListener("focusin", onFocus);
      panel.hidden = true;
      panel.classList.remove("fullscreen");
      panel.replaceChildren();
      document.body?.classList?.remove("artifact-panel-open");
      onClose?.();
    },
  };
  window.addEventListener("keydown", onKey, true);          // before the page's own Escape (main.js)
  document.addEventListener("focusin", onFocus);
  current = host;
  return host;
}

/** A dialog as the viewer's host, where the page has no panel: the same viewer, its own header (the dialog's hidden). */
export function openDialogHost({ onClose } = {}) {
  current?.close();
  let host = null;
  const { close, body, dialog } = openDialog({ title: t("Applice"), wide: true,
    onClose: () => { if (current === host) current = null; onClose?.(); } });
  dialog.classList.add("artifact-viewer");
  body.classList.add("artifact-viewer-body");
  host = { body, docked: false, element: dialog, close, isFullscreen: () => false, setFullscreen: () => false };
  current = host;
  return host;
}

/** The artifact panel's host when the page has one, else a dialog. */
export function openArtifactHost(options = {}) {
  return openPanelHost(options) || openDialogHost(options);
}

/**
 * Ctrl+Shift+A: hides the panel when it shows an artifact, else opens the last one again (open(client, id), the
 * viewer's openArtifactViewer). False when there is nothing to show.
 * @param {(client: any, id: string) => any} open
 * @param {any} [client]
 */
export function togglePanel(open, client = null) {
  if (current?.docked) { current.close(); return true; }
  if (!last?.id || !panelElement()) return false;
  open(last.client || client, last.id);
  return true;
}

/** Ctrl+.: the open panel switches between Preview and Code (its header's other segment). */
export function toggleMode() {
  const panel = panelElement();
  if (!panel || panel.hidden) return false;
  const other = /** @type {HTMLElement|null} */ (panel.querySelector(".artifact-segment:not(.on)"));
  other?.click();
  return Boolean(other);
}

/** Closes the artifact shown, if any (the chat was changed, the artifact deleted elsewhere). */
export function closeArtifactHost() {
  current?.close();
}

/**
 * Short notifications at the bottom centre.
 *
 * UI audit, 27/11 (WCAG 2.2.1, 3.3.1): a notice fades after a while, but never while the pointer or the focus is on
 * it, and every notice has its close button; an error stays until it is closed (each failure keeps its own message,
 * only the last five are kept), so a message about what went wrong cannot vanish before it is read.
 */

import { t } from "../i18n/index.js";
import { el, icon } from "../utils/dom.js";
import { ICONS } from "../utils/icons.js";

const TOAST_DURATION_MS = 5000;
const ERRORS_KEPT = 5;                    // errors stay until closed: the oldest goes when a sixth arrives

// Captured when the module loads (before any answer is rendered): a later element with the same id cannot replace it
let toastLayerElement = typeof document !== "undefined" && typeof document.getElementById === "function"
  ? document.getElementById("toast-layer") : null;

/** The layer that hosts the toasts (the element of index.html, captured at start-up). */
export function toastLayer() {
  if (!toastLayerElement) toastLayerElement = document.getElementById("toast-layer");
  return toastLayerElement;
}

export function showToast(message, { error = false } = {}) {
  const layer = toastLayer();
  if (error) {
    const errors = [...(layer.children || [])].filter((node) => node.classList?.contains("toast") && node.classList.contains("error"));
    errors.slice(0, Math.max(0, errors.length - ERRORS_KEPT + 1)).forEach((node) => node.remove());
  }
  // An error is announced at once by screen readers (role="alert"); the others wait (the layer is aria-live="polite")
  const toast = el(`div.toast${error ? ".error" : ""}`, { text: message, role: error ? "alert" : null });
  toast.append(el("button.toast-close", { type: "button", title: t("Close"), "aria-label": t("Close"),
    onclick: () => toast.remove() }, [icon(ICONS.close)]));
  layer.append(toast);
  if (error) return;
  let timer = setTimeout(() => toast.remove(), TOAST_DURATION_MS);
  const hold = () => { clearTimeout(timer); timer = null; };
  const release = () => {
    if (timer || toast.matches?.(":hover, :focus-within")) return;
    timer = setTimeout(() => toast.remove(), TOAST_DURATION_MS);
  };
  toast.addEventListener("mouseenter", hold);
  toast.addEventListener("focusin", hold);
  toast.addEventListener("mouseleave", release);
  toast.addEventListener("focusout", release);
}

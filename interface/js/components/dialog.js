/**
 * Generic modal dialog (used by permissions, memory, settings).
 *
 * Accessibility: role="dialog" + aria-modal, named by its title (aria-labelledby); the focus enters the dialog,
 * Tab / Shift+Tab stay inside the dialog in the foreground, Esc closes it, and the focus goes back where it was.
 */

import { t } from "../i18n/index.js";
import { el, icon } from "../utils/dom.js";
import { ICONS } from "../utils/icons.js";

// Captured when the module loads (before any answer is rendered): a later element with the same id
// (e.g. from untrusted markup) can never take its place.
let dialogLayerElement = typeof document !== "undefined" && typeof document.getElementById === "function"
  ? document.getElementById("dialog-layer") : null;
let dialogCount = 0;                       // unique ids for the titles (aria-labelledby)

// What the Tab key can reach inside a dialog
const FOCUSABLE = "a[href], button:not([disabled]), input:not([disabled]):not([type=hidden]), select:not([disabled]), "
  + "textarea:not([disabled]), summary, [tabindex]:not([tabindex='-1']), [contenteditable='true']";

/** The layer that hosts the dialogs (the element of index.html, captured at start-up). */
export function dialogLayer() {
  if (!dialogLayerElement) dialogLayerElement = document.getElementById("dialog-layer");
  return dialogLayerElement;
}

/** The elements of a dialog the Tab key moves between, in order (hidden ones excluded). */
export function focusableElements(dialog) {
  return [...dialog.querySelectorAll(FOCUSABLE)].filter((node) => !node.closest("[hidden]") && node.getClientRects().length > 0);
}

/**
 * Opens a dialog. Returns { close, body, footer, dialog }.
 * options: { title, wide, closable, onClose, headerExtra }
 */
export function openDialog({ title, wide = false, closable = true, onClose, headerExtra } = {}) {
  const layer = dialogLayer();
  const body = el("div.dialog-body");
  const footer = el("div.dialog-footer");
  const closeButton = closable ? el("button.icon-button", { title: t("Close"), "aria-label": t("Close") }, [icon(ICONS.close)]) : null;
  dialogCount += 1;
  const titleId = `dialog-title-${dialogCount}`;
  const dialog = el(`div.dialog${wide ? ".wide" : ""}`, { role: "dialog", "aria-modal": "true", "aria-labelledby": titleId }, [
    el("div.dialog-header", {}, [el(`h2#${titleId}`, { text: title }), headerExtra, closeButton]),
    body,
    footer,
  ]);
  const backdrop = el("div.dialog-backdrop", {}, [dialog]);
  const previouslyFocused = document.activeElement;
  dialog.tabIndex = -1;

  let closed = false;
  const close = () => {
    if (closed) return;                    // a second call (button then Esc, onClose re-entry) does nothing
    closed = true;
    backdrop.remove();
    document.removeEventListener("keydown", onKey);
    previouslyFocused?.focus?.();          // the focus goes back where it was before
    if (onClose) onClose();
  };
  const onKey = (event) => {
    if (backdrop !== layer.lastElementChild) return;          // only the dialog in the foreground reacts
    // Esc closes only the dialog in the foreground (with stacked dialogs it does not close them all)
    if (event.key === "Escape") {
      if (!closable) return;
      event.stopImmediatePropagation();
      close();
    } else if (event.key === "Tab") {
      // The focus stays inside the modal dialog: from the last element back to the first, and the other way round
      const items = focusableElements(dialog);
      if (!items.length) { event.preventDefault(); dialog.focus(); return; }
      const first = items[0];
      const last = items[items.length - 1];
      const active = document.activeElement;
      const inside = dialog.contains(active);
      if (event.shiftKey && (!inside || active === first || active === dialog)) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && (!inside || active === last)) {
        event.preventDefault();
        first.focus();
      }
    }
  };

  if (closeButton) closeButton.addEventListener("click", close);
  // A click outside closes the dialog, but not once something was typed in it (UI audit 27/11: a stray click lost a
  // filled form): then only the close button, Escape or the dialog's own buttons close it, and the dialog nods
  let edited = false;
  dialog.addEventListener("input", () => { edited = true; });
  if (closable) backdrop.addEventListener("mousedown", (event) => {
    if (event.target !== backdrop) return;
    if (!edited) { close(); return; }
    dialog.classList.remove("dialog-nudge");
    void dialog.offsetWidth;                                   // the nod runs again on a second click
    dialog.classList.add("dialog-nudge");
  });
  document.addEventListener("keydown", onKey);
  layer.append(backdrop);
  // The focus enters the dialog (useful from the keyboard and for screen readers); not once it is already closed
  setTimeout(() => {
    if (!closed) (dialog.querySelector("input, textarea, select") || footer.querySelector("button") || dialog).focus();
  }, 0);
  return { close, body, footer, dialog };
}

/**
 * A yes/no question in the app's own dialog, in place of the browser's window.confirm (UI audit 27/11: the same
 * look, keys and focus everywhere, the confirming button named after the action and red when it destroys).
 * @param {string} message @param {{title?: string, label?: string, danger?: boolean}} [options]
 */
export function askConfirm(message, { title = t("Confirm"), label = t("Continue"), danger = false } = {}) {
  return confirmDialog(title, message, label, danger);
}

/**
 * A short text asked in the app's own dialog, in place of the browser's window.prompt (same look, keys and focus as
 * the other dialogs); with secret the field is a password field, so a key or token is never shown in clear.
 * Resolves to the text typed, or null when cancelled or left empty.
 * @param {string} title @param {string} message @param {{label?: string, secret?: boolean}} [options]
 */
export function askText(title, message, { label = t("Continue"), secret = false } = {}) {
  return new Promise((resolve) => {
    let answered = false;
    const { close, body, footer, dialog } = openDialog({ title, onClose: () => { if (!answered) resolve(null); } });
    dialog.classList.add("text-dialog");
    const input = el("input", { type: secret ? "password" : "text", autocomplete: secret ? "off" : "on",
      "aria-label": message, spellcheck: "false" });
    const done = () => { const value = input.value.trim(); answered = true; close(); resolve(value || null); };
    input.addEventListener("keydown", (event) => { if (event.key === "Enter") { event.preventDefault(); done(); } });
    body.append(el("p", { text: message }), input);
    footer.append(
      el("button.button", { text: t("Cancel"), onclick: () => close() }),
      el("button.button.primary", { text: label, onclick: done }),
    );
  });
}

/** Simple confirmation (Yes/No) that returns a boolean promise. */
export function confirmDialog(title, message, confirmLabel = t("Confirm"), danger = false) {
  return new Promise((resolve) => {
    let answered = false;
    const { close, body, footer, dialog } = openDialog({ title, onClose: () => { if (!answered) resolve(false); } });
    dialog.classList.add("confirm-dialog");                  // a yes/no question (tests answer it by this class)
    body.append(el("p", { text: message }));
    footer.append(
      el("button.button", { text: t("Cancel"), onclick: () => close() }),
      el(`button.button.${danger ? "danger" : "primary"}`, { text: confirmLabel, onclick: () => { answered = true; close(); resolve(true); } }),
    );
  });
}

// @ts-check
/**
 * "Select an element" (docs/ARTIFACTS.md §7): the viewer's select mode. The header's toggle turns it on in the page
 * (the runtime bridge's "pick" command, bridge_live.py): hovering outlines an element, a click or Enter picks it, the
 * arrows move to the parent, the first child and the siblings, Escape leaves. The page answers with a stable locator
 * (artifact_live_notice.js liveParams: {selector, id, tag, html, text}); a small card then asks what should change in
 * that element, and the request goes to the artifact's chat (artifact_chat_pane.js ask) with the element as
 * `artifact_element`, so CarlEgid changes that element only (engine/assistant/artifacts/element_target.py).
 *
 *   PICK_KINDS                       the kinds whose page can pick (= bridge_live.py PICK_KINDS)
 *   elementLabel(target)             "h2#title", "button.primary" or the tag
 *   createPicker({stage, ask, onChange})   {bridge(command), notice(params), toggle(), isOn(), close(), destroy()}
 *
 * The page gains nothing: the command is the bridge's (nonce, its own frame only) and the notice is checked and cut
 * like every other. The card is a dialog with a label; Enter sends, Escape closes it and gives the focus back.
 */

import { t } from "../i18n/index.js";
import { el, icon } from "../utils/dom.js";
import { LUCIDE } from "../utils/lucide_icons.js";
import { showToast } from "./toast.js";

export const PICK_KINDS = new Set(["page", "react", "document", "svg", "dashboard", "design"]);
const MAX_REQUEST_CHARS = 600;

/** @param {{tag?: string, id?: string, selector?: string}} target */
export function elementLabel(target) {
  const tag = String(target?.tag || "") || t("element");
  if (target?.id) return `${tag}#${target.id}`;
  const last = String(target?.selector || "").split(">").pop()?.trim() || "";
  const classes = /^[a-z][a-z0-9-]*((?:\.[\w-]+)+)/i.exec(last)?.[1] || "";
  return `${tag}${classes}`;
}

/**
 * @param {{stage: HTMLElement, ask: (text: string, target: any) => Promise<boolean>|boolean,
 *          onChange?: (on: boolean) => void, focusPage?: () => void}} options focusPage: the frame takes the keyboard
 *          when select mode starts (the arrows and Enter work at once)
 */
export function createPicker({ stage, ask, onChange, focusPage }) {
  /** @type {((event: string, data: object) => boolean)|null} */
  let command = null;
  let on = false;
  /** @type {HTMLElement|null} */
  let card = null;

  const set = (/** @type {boolean} */ value) => {
    const changed = on !== value;
    on = value;
    if (command) command("pick", { on: value });
    if (changed) onChange?.(on);
  };
  const close = () => {
    card?.remove();
    card = null;
  };
  // the header is drawn again after every change: its toggle is found again
  const restoreFocus = () => /** @type {HTMLElement|null} */ (document.querySelector?.(".artifact-pick-toggle"))?.focus();

  /** @param {any} target */
  const showCard = (target) => {
    close();
    const label = elementLabel(target);
    const input = /** @type {HTMLTextAreaElement} */ (el("textarea.artifact-pick-input", {
      rows: 2, maxlength: MAX_REQUEST_CHARS, placeholder: t("What should change in it?"),
      "aria-label": t("What should change in {element}?", { element: label }),
    }));
    const send = /** @type {HTMLButtonElement} */ (el("button.button.small.primary.artifact-pick-send", { type: "button", disabled: true },
      [icon(LUCIDE.arrowUp), el("span", { text: t("Send") })]));
    const submit = async () => {
      const request = input.value.trim();
      if (!request) return;
      send.disabled = true;
      const text = t("In the element {element} of the page: {request}", { element: label, request });
      let sent = false;
      try { sent = Boolean(await ask(text, target)); } catch (error) { showToast(/** @type {Error} */ (error).message, { error: true }); }
      if (!sent) { send.disabled = false; showToast(t("Wait for the current answer to finish, then send again"), { error: true }); return; }
      close();
    };
    input.addEventListener("input", () => { send.disabled = !input.value.trim(); });
    input.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && !event.shiftKey && !event.isComposing) { event.preventDefault(); submit(); }
    });
    send.addEventListener("click", submit);
    card = el("div.artifact-pick-card", { role: "dialog", "aria-label": t("Change one element") }, [
      el("div.artifact-pick-head", {}, [
        el("span.artifact-pick-icon", { "aria-hidden": "true" }, [icon(LUCIDE.squareDashedMousePointer)]),
        el("code.artifact-pick-element", { text: label, title: String(target.selector || "") }),
        target.text ? el("span.artifact-pick-text.muted", { text: String(target.text).slice(0, 90) }) : null,
        el("button.artifact-tool.compact", { type: "button", title: t("Close"), "aria-label": t("Close"),
          onclick: () => { close(); restoreFocus(); } }, [icon(LUCIDE.x)]),
      ]),
      input,
      el("div.artifact-pick-actions", {}, [
        el("span.artifact-pick-hint.muted", { text: t("Only this element changes: a new version you can compare and undo.") }),
        el("button.button.small", { type: "button", onclick: () => { close(); set(true); focusPage?.(); } },
          [icon(LUCIDE.squareDashedMousePointer), el("span", { text: t("Select another") })]),
        send,
      ]),
    ]);
    card.addEventListener("keydown", (event) => {
      if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); close(); restoreFocus(); }
    });
    stage.append(card);
    input.focus();
  };

  return {
    /** A new frame's bridge: select mode starts off there. @param {(event: string, data: object) => boolean} next */
    bridge(next) {
      command = next;
      close();
      if (on) { on = false; onChange?.(false); }
    },
    /** The page's "pick" notice. @param {any} params */
    notice(params) {
      if (!on) return;                                       // not asked for (a page cannot open the card itself)
      if (!params || params.cancel) { set(false); restoreFocus(); return; }
      set(false);
      showCard(params);
    },
    toggle() {
      if (!command) return;
      close();
      set(!on);
      if (on) focusPage?.();
    },
    isOn: () => on,
    close,
    destroy() { close(); if (on) set(false); command = null; },
  };
}

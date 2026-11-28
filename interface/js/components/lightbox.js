/**
 * The enlarged image of a chat (a click on an image in an answer): a modal over the page.
 */

import { t } from "../i18n/index.js";
import { el, icon } from "../utils/dom.js";
import { ICONS } from "../utils/icons.js";

/** The enlarged image: a modal with its close button, the focus inside while open and back on the opener after
 *  (UI audit 27/11); a click anywhere or Escape closes it. */
export function openLightbox(url) {
  const opener = /** @type {HTMLElement|null} */ (document.activeElement);
  const close = () => {
    box.remove();
    document.removeEventListener("keydown", onKey);
    if (opener?.isConnected) opener.focus();
  };
  const onKey = (event) => {
    if (event.key === "Escape") close();
    else if (event.key === "Tab") { event.preventDefault(); closeButton.focus(); }      // the only control: it stays
  };
  const closeButton = el("button.lightbox-close", { type: "button", title: t("Close"), "aria-label": t("Close") },
    [icon(ICONS.close)]);
  const box = el("div.lightbox", { onclick: close, role: "dialog", "aria-modal": "true", "aria-label": t("Enlarged image") },
    [el("img", { src: url, alt: t("Enlarged image") }), closeButton]);
  document.addEventListener("keydown", onKey);
  document.body.append(box);
  closeButton.focus();
}

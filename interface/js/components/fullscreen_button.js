// @ts-check
/**
 * Full screen, just after the CarlEgid logo in the sidebar's header (the owner, 2026-12-10): one press puts the whole
 * page in full screen, the next one (or Esc, or the browser's own F11 / exit) brings it back as it was. The icon and
 * the label follow the real state (fullscreenchange), so they never lie after the browser's own exit. Hidden where the
 * browser offers no full screen (an iPhone's Safari, an embedded view that does not allow it).
 */

import { t } from "../i18n/index.js";
import { el, icon } from "../utils/dom.js";

const ENTER_ICON = '<path d="M8 3H5a2 2 0 0 0-2 2v3"/><path d="M21 8V5a2 2 0 0 0-2-2h-3"/>'
  + '<path d="M3 16v3a2 2 0 0 0 2 2h3"/><path d="M16 21h3a2 2 0 0 0 2-2v-3"/>';
const EXIT_ICON = '<path d="M8 3v3a2 2 0 0 1-2 2H3"/><path d="M21 8h-3a2 2 0 0 1-2-2V3"/>'
  + '<path d="M3 16h3a2 2 0 0 1 2 2v3"/><path d="M16 21v-3a2 2 0 0 1 2-2h3"/>';

/** @returns {HTMLElement | null} the button (null: no full screen in this browser, or no logo to place it after) */
export function startFullscreenButton() {
  const brand = document.querySelector(".sidebar-header .brand");
  if (!brand || !document.fullscreenEnabled) return null;
  const button = el("button.icon-button.fullscreen-button", { type: "button" });
  const show = () => {
    const on = Boolean(document.fullscreenElement);
    const label = on ? t("Exit full screen") : t("Full screen");
    button.replaceChildren(icon(on ? EXIT_ICON : ENTER_ICON));
    button.title = label;
    button.setAttribute("aria-label", label);
    button.setAttribute("aria-pressed", String(on));
    button.classList.toggle("on", on);
  };
  button.addEventListener("click", async () => {
    try {
      if (document.fullscreenElement) await document.exitFullscreen();
      else await document.documentElement.requestFullscreen({ navigationUI: "hide" });
    } catch (_) { /* refused by the browser (no user gesture, a policy): the state stays as it is */ }
    show();
  });
  document.addEventListener("fullscreenchange", show);
  show();
  brand.after(button);
  return button;
}

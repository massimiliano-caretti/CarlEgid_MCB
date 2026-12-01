/**
 * "A new version is available" (FEAT-2): a small notice for the owner when updates.notify is on and the engine's daily
 * check found a newer version on GitHub. It reads only GET /api/config "update_notice" (engine/app/updates.py notice():
 * the saved check, never a request to GitHub of its own). main.js imports this module only when that field is set, so
 * with the setting off nothing is loaded or asked at start. Closing the notice hides it for that new version (this
 * browser remembers it); a later version shows it again. Its button opens Settings at Updates.
 */

import { t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { el, icon } from "../utils/dom.js";
import { ICONS } from "../utils/icons.js";
import { toastLayer } from "./toast.js";

const DISMISSED_KEY = "carlegid.updateNotice.dismissed";   // the remote head the owner closed the notice for
const FIND_SECTION_MS = 4000;                              // Settings loads its Updates section on opening

function dismissed() {
  try { return localStorage.getItem(DISMISSED_KEY) || ""; } catch (_) { return ""; }
}

function dismiss(head) {
  try { localStorage.setItem(DISMISSED_KEY, head); } catch (_) { /* storage not available: shown again next time */ }
}

/** Opens Settings and brings its Updates section into view once it is there. */
export function openUpdatesSettings() {
  document.getElementById("open-settings")?.click();
  const started = Date.now();
  const look = () => {
    const section = document.querySelector(".updates-settings");
    if (section?.firstChild) section.scrollIntoView({ block: "start", behavior: "smooth" });
    else if (Date.now() - started < FIND_SECTION_MS) requestAnimationFrame(look);
  };
  requestAnimationFrame(look);
}

/**
 * Shows the notice for `notice` ({version, head, behind}); returns it, or null when there is nothing to show (no
 * head, already closed for this version, or already on screen).
 */
export async function showUpdateNotice(notice) {
  if (!notice?.head || dismissed() === notice.head) return null;
  const layer = toastLayer();
  if (!layer || layer.querySelector(".update-notice")) return null;
  await loadPageCatalog("updates");
  const text = notice.version
    ? t("A new version of CarlEgid is available ({version}): open Settings > Updates.", { version: notice.version })
    : t("A new version of CarlEgid is available: open Settings > Updates.");
  const box = el("div.toast.update-notice", { role: "status" }, [el("span", { text })]);
  box.append(
    el("button.button.small", { type: "button", text: t("Open Updates"), onclick: () => { box.remove(); openUpdatesSettings(); } }),
    el("button.toast-close", { type: "button", title: t("Close"), "aria-label": t("Close"),
      onclick: () => { dismiss(notice.head); box.remove(); } }, [icon(ICONS.close)]),
  );
  layer.append(box);
  return box;
}

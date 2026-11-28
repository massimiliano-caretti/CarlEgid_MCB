/**
 * CarlEgid's version in the chat (engine/core/version.py; the owner, 2026-11-06): the engine's version under the
 * message box, and a warning when this page was built with an older one (a cached page: reload to get the latest).
 * The engine's comes from /api/config "version"; this page's from version.js (scripts/dev/bump_version.py).
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { CARLEGID_VERSION } from "../version.js";

function parse(text) {
  const found = /^G:(\d{3})\.(\d{4})$/.exec(String(text || "").trim());
  return found ? [Number(found[1]), Number(found[2])] : null;
}

/** -1, 0, 1 like a comparator; null when either is not a version. */
export function compareVersions(a, b) {
  const x = parse(a), y = parse(b);
  if (!x || !y) return null;
  return x[0] - y[0] || x[1] - y[1] ? Math.sign(x[0] - y[0] || x[1] - y[1]) : 0;
}

async function reloadLatest() {
  try {                                                       // the old page lives in the service worker's cache
    if ("caches" in window) for (const key of await caches.keys()) await caches.delete(key);
    const registrations = navigator.serviceWorker ? await navigator.serviceWorker.getRegistrations() : [];
    for (const registration of registrations) await registration.update();
  } catch (_) { /* a reload still asks the server */ }
  window.location.reload();
}

/** The version line under the message box (added once, kept current); returns it, or null without a version. */
export function showVersion(config, footer = document.querySelector(".composer-area")) {
  const engine = config?.version || "";
  if (!engine || !footer) return null;
  let line = footer.querySelector(".carlegid-version");
  if (!line) {
    line = el("p.carlegid-version.muted.small", { role: "note" });
    footer.append(line);
  }
  line.replaceChildren();
  const older = compareVersions(CARLEGID_VERSION, engine) < 0;
  line.append(el("span", { text: t("CarlEgid {version}", { version: engine }) }));
  if (older) {
    line.classList.add("stale");
    line.append(el("span", { text: ` · ${t("this page is older ({page}): reload to get the latest", { page: CARLEGID_VERSION })}` }),
      el("button.button.small", { text: t("Reload"), onclick: reloadLatest }));
  } else {
    line.classList.remove("stale");
  }
  return line;
}

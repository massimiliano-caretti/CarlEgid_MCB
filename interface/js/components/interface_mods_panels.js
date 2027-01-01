// @ts-check
/**
 * The enabled panel mods (RG-9, engine/assistant/interface_mods/panel.py) in a column of their own beside the chat
 * (aside#mod-panels, the last column of .app): never in or over the message box. Each panel is a <details> with its
 * title and its page, framed like an AppliCE page: the engine serves it under /a/ with the artifact's policy and
 * window.carlegid first, the frame is sandbox="allow-scripts" (an opaque origin, also on the artifacts origin: a panel
 * never gets allow-same-origin), no referrer, and its bridge is interface_mods_bridge.js (reads only). The column folds
 * to a narrow strip (remembered in this browser); it is not shown on a narrow screen (css/dialogs.css).
 *
 *  showPanels(client, mods)    the column holds exactly the enabled panels of `mods` (none: the column goes); a panel
 *                              whose mod did not change keeps its frame
 *  panelFrame(client, mod)     {frame, stop()}: one panel's frame with its bridge running (also Settings > Mods' preview)
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { artifactAddress } from "./artifacts_api.js";
import { PanelBridge } from "./interface_mods_bridge.js";

export const PANEL_SANDBOX = "allow-scripts";
const COLUMN_ID = "mod-panels";
const FOLDED_KEY = "carlegid.modPanelsFolded";
/** @type {Map<string, {node: HTMLElement, stop: () => void, stamp: string}>} */
const shown = new Map();

/** @param {{request: (path: string, options?: any) => Promise<any>, url: (path: string) => string}} client @param {any} mod */
export function panelFrame(client, mod) {
  const frame = /** @type {HTMLIFrameElement} */ (el("iframe.mod-panel-frame", { sandbox: PANEL_SANDBOX,
    referrerpolicy: "no-referrer", title: String(mod.title || mod.name) }));
  const bridge = new PanelBridge({ frame, client, mod });
  frame.src = bridge.frameSource(artifactAddress(client, String(mod.frame_url || "")));
  bridge.start();
  return { frame, stop: () => bridge.stop() };
}

function folded() {
  try { return localStorage.getItem(FOLDED_KEY) === "1"; } catch (_) { return false; }
}

/** @returns {HTMLElement} */
function column() {
  const existing = document.getElementById(COLUMN_ID);
  if (existing) return existing;
  const aside = el(`aside.mod-panels${folded() ? ".folded" : ""}#${COLUMN_ID}`, { "aria-label": t("Panels") });
  const fold = el("button.icon-button.mod-panels-fold", { type: "button", text: folded() ? "‹" : "›",
    title: t("Fold or unfold the panels"), "aria-label": t("Fold or unfold the panels"),
    "aria-expanded": String(!folded()), onclick: () => {
      const now = aside.classList.toggle("folded");
      fold.textContent = now ? "‹" : "›";
      fold.setAttribute("aria-expanded", String(!now));
      try { localStorage.setItem(FOLDED_KEY, now ? "1" : "0"); } catch (_) { /* private mode */ }
    } });
  aside.append(el("div.mod-panels-head", {}, [el("span.mod-panels-title", { text: t("Panels") }), fold]));
  (document.getElementById("app") || document.body).append(aside);
  return aside;
}

/** @param {any} client @param {any[]} mods */
export function showPanels(client, mods) {
  const panels = (mods || []).filter((mod) => mod && mod.kind === "panel" && mod.enabled && mod.frame_url);
  const wanted = new Map(panels.map((mod) => [mod.name, `${mod.version}|${mod.updated_at || ""}`]));
  for (const [name, entry] of shown) {
    if (wanted.get(name) === entry.stamp) continue;
    entry.stop();
    entry.node.remove();
    shown.delete(name);
  }
  if (!panels.length) {
    document.getElementById(COLUMN_ID)?.remove();
    return;
  }
  const aside = column();
  for (const mod of panels) {
    if (!shown.has(mod.name)) {
      const { frame, stop } = panelFrame(client, mod);
      const node = el("details.mod-panel", { open: true }, [el("summary", { text: String(mod.title || mod.name) }), frame]);
      shown.set(mod.name, { node, stop, stamp: wanted.get(mod.name) || "" });
      aside.append(node);                             // a frame is never moved: that would load its page again
    }
  }
}

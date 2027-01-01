// @ts-check
/**
 * The chat card of an interface mod CarlEgid drafted (RG-9, the mod_create tool, engine/tools/personal/mod_create.py;
 * attachment kind "interface_mod": {mod, mod_kind, title}). The card reads the mod's state from the engine when it is
 * drawn (GET /api/interface-mods: a reloaded chat shows it as it is now) and shows the same preview as Settings > Mods
 * (a theme's card drawn with its own tokens, a panel's page on demand in its sandbox, a command's "/name" and
 * template, a status segment's line). A draft changes nothing on the page: one click on Enable applies it
 * (interface_mods_apply.js) and Disable takes it away; Settings > Mods lists it too. The chat bar is never changed by
 * a mod.
 *
 *  fillCard(box, file, client)   draws the card into `box` (turn_views.js, loaded on demand)
 */

import { mark, t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { applyMods } from "./interface_mods_apply.js";
import { panelPreview, statusPreview, themePreview } from "./interface_mods_settings.js";
import { showToast } from "./toast.js";

const PATH = "/api/interface-mods";
const KIND_LABELS = { theme: mark("Theme"), panel: mark("Panel"), command: mark("Command"), status: mark("Status segment") };

/** The mod's preview, as in Settings > Mods. @param {any} client @param {any} mod @param {Set<() => void>} running */
function preview(client, mod, running) {
  if (mod.kind === "theme") return [themePreview(mod)];
  if (mod.kind === "status") return [statusPreview(mod.template || "")];
  if (mod.kind === "command") {
    return [el("div.mod-draft-command", {}, [el("code", { text: `/${mod.command}` }),
      el("div.muted.mods-template", { text: mod.template || "" })])];
  }
  const [button, box] = panelPreview(client, mod, running);
  return [el("div.mod-draft-panel", {}, [button]), box];
}

/**
 * @param {HTMLElement} box @param {{mod?: string, mod_kind?: string, title?: string}} file
 * @param {{request: (path: string, options?: any) => Promise<any>, url: (path: string) => string}} client
 */
export async function fillCard(box, file, client) {
  /** @type {Set<() => void>} the bridge of a panel previewed here */
  const running = new Set();
  /** @param {any} view */
  const draw = (view) => {
    for (const stop of running) stop();
    running.clear();
    const mod = view?.on ? (view.mods || []).find((/** @type {any} */ item) => item.name === file.mod) : null;
    box.classList.toggle("enabled", Boolean(mod?.enabled));
    if (!view?.on || !mod) {
      box.replaceChildren(el("p.muted", { text: !view?.on ? t("Interface mods are off (interface.mods in the settings)")
        : t("This mod is no longer there: it was removed or renamed.") }));
      return;
    }
    const name = encodeURIComponent(mod.name);
    const toggle = el(`button.button.small${mod.enabled ? "" : ".primary"}`, { type: "button",
      text: mod.enabled ? t("Disable") : t("Enable"), onclick: async () => {
        toggle.setAttribute("disabled", "");
        try {
          const next = await client.request(`${PATH}/${name}/${mod.enabled ? "disable" : "enable"}`, { method: "POST" });
          await applyMods(client, next);
          draw(next);
          showToast(mod.enabled ? t("Mod disabled") : t("Mod enabled"));
        } catch (error) {
          toggle.removeAttribute("disabled");
          showToast(error.message, { error: true });
        }
      } });
    box.replaceChildren(
      el("div.mod-draft-head", {}, [el("span.mod-draft-badge", { text: mod.enabled ? t("enabled") : t("Draft") }),
        el("strong", { text: mod.title }), el("span.muted", { text: ` · ${t(KIND_LABELS[mod.kind] || mod.kind)}` })]),
      ...preview(client, mod, running),
      mod.enabled ? null : el("p.muted.mod-draft-hint", {
        text: t("Nothing on the page changes until you enable it, here or in Settings > Mods.") }),
      el("div.mod-draft-actions", {}, [toggle]));
  };
  box.setAttribute("aria-label", String(file.title || file.mod || ""));
  try {
    draw(await client.request(PATH));
  } catch (_) {
    box.remove();                                     // not the owner, or an engine without the mods
  }
}

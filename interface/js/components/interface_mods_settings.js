// @ts-check
/**
 * Settings > Mods (RG-9, /api/interface-mods, owner only): the interface mods of the account, shown only while
 * interface.mods is on. Each mod: its title, kind and version, a preview card drawn with its own tokens (the page is
 * not changed by a preview), Enable (one theme at a time), Disable, Remove (to the Trash, after a confirmation). Below,
 * a mod is added from its manifest and its theme (":root { --token: value; }", the interface's design tokens only).
 * The chat bar is never changed by a mod (interface_mods_theme.js).
 *
 *  renderModsSettings(place, client)
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { confirmDialog } from "./dialog.js";
import { applyModTheme, previewStyle } from "./interface_mods_theme.js";
import { showToast } from "./toast.js";

const PATH = "/api/interface-mods";
const EXAMPLE_MANIFEST = '{"name": "green-contrast", "kind": "theme", "version": "1.0", '
  + '"title": "Green, high contrast"}';

/** A small card drawn with the mod's tokens: a surface, text, softer text and an accent button. @param {any} mod */
function preview(mod) {
  return el("div.mods-preview", { style: previewStyle(mod.tokens || {}), "aria-hidden": "true" }, [
    el("span.mods-preview-text", { text: "Aa" }), el("span.mods-preview-soft", { text: "Aa" }),
    el("span.mods-preview-accent", { text: "Aa" })]);
}

/** @param {HTMLElement} place @param {{request: (path: string, options?: any) => Promise<any>}} client */
export async function renderModsSettings(place, client) {
  let view;
  try {
    view = await client.request(PATH);
  } catch (_) {
    place.remove();                                    // not the owner, or an engine without it
    return;
  }
  if (!view?.on) { place.remove(); return; }
  const list = el("ul.mods-list");
  const send = async (path, options, done) => {
    try {
      render(await client.request(path, options));
      showToast(done);
    } catch (error) {
      showToast(error.message, { error: true });
    }
  };
  /** @param {any} mod */
  const item = (mod) => {
    const name = encodeURIComponent(mod.name);
    const toggle = el("button.button.small", { type: "button", text: mod.enabled ? t("Disable") : t("Enable"),
      onclick: () => send(`${PATH}/${name}/${mod.enabled ? "disable" : "enable"}`, { method: "POST" },
        mod.enabled ? t("Mod disabled") : t("Mod enabled")) });
    const remove = el("button.button.small", { type: "button", text: t("Remove"), onclick: async () => {
      if (await confirmDialog(t("Remove the mod?"), t("\"{title}\" goes to the Trash; it can be restored from there.",
        { title: mod.title }), t("Remove"), true)) send(`${PATH}/${name}`, { method: "DELETE" }, t("Removed"));
    } });
    return el(`li.mods-item${mod.enabled ? ".enabled" : ""}`, {}, [preview(mod),
      el("div.mods-item-text", {}, [el("strong", { text: mod.title }),
        el("span.muted", { text: ` · ${mod.kind} ${mod.version}${mod.enabled ? ` · ${t("enabled")}` : ""}` }),
        mod.description ? el("div.muted", { text: mod.description }) : null]),
      el("div.mods-item-actions", {}, [toggle, remove])]);
  };
  /** @param {any} next */
  const render = (next) => {
    view = next;
    applyModTheme(view.on ? view.theme : null);
    list.replaceChildren(...(view.mods.length ? view.mods.map(item)
      : [el("li.muted", { text: t("No mods yet.") })]));
  };
  const manifest = /** @type {HTMLTextAreaElement} */ (el("textarea.mods-manifest", { rows: 2, spellcheck: "false",
    "aria-label": t("Manifest (JSON)"), placeholder: EXAMPLE_MANIFEST }));
  const css = /** @type {HTMLTextAreaElement} */ (el("textarea.mods-css", { rows: 5, spellcheck: "false",
    "aria-label": t("Theme"), placeholder: ":root {\n  --bg-app: #000000;\n  --text: #39ff14;\n}" }));
  const save = el("button.button.small", { type: "button", text: t("Save the mod"), onclick: () => {
    let body;
    try { body = { manifest: JSON.parse(manifest.value || "{}"), css: css.value }; } catch (_) {
      showToast(t("The manifest is not valid JSON"), { error: true });
      return;
    }
    send(PATH, { method: "PUT", body }, t("Saved"));
  } });
  place.append(el("h3", { text: t("Mods") }),
    el("p.muted", { text: t("Themes made for this interface: only its design tokens, text readable on every surface (4.5:1). One theme at a time; the chat bar never changes.") }),
    list, el("details.mods-add", {}, [el("summary", { text: t("Add a mod") }), manifest, css, save]));
  render(view);
}

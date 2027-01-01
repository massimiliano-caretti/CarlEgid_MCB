// @ts-check
/**
 * Settings > Mods (RG-9, /api/interface-mods, owner only): the interface mods of the account, shown only while
 * interface.mods is on. Each mod: its title, kind and version, a preview (a theme: a card drawn with its own tokens,
 * the page is not changed; a panel: its page in a sandboxed frame, on demand; a command: "/name" and its template; a
 * status segment: its line with today's values, drawn as in the top bar), Enable (one theme at a time, a few panels and
 * segments), Disable, Remove (to the Trash, after a confirmation). Below, a mod is added: its kind, its manifest and its
 * content (a theme's tokens, a panel's page, a command's prompt template, a status segment's template, previewed live
 * while it is written). The chat bar is never changed by a mod (interface_mods_theme.js, interface_mods_panels.js,
 * interface_mods_commands.js, interface_mods_status.js).
 *
 *  renderModsSettings(place, client)
 *  themePreview(mod), statusPreview(template), panelPreview(client, mod, running)   the previews, also of the
 *                                    chat card of a mod CarlEgid drafted (interface_mods_card.js)
 */

import { mark, t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { confirmDialog } from "./dialog.js";
import { applyMods } from "./interface_mods_apply.js";
import { currentValues, MAX_TEMPLATE, renderTemplate, VALUES } from "./interface_mods_status.js";
import { previewStyle } from "./interface_mods_theme.js";
import { showToast } from "./toast.js";

const PATH = "/api/interface-mods";
/** kind -> [the manifest's example, the content's example, the content's label] */
const KINDS = {
  theme: ['{"name": "green-contrast", "kind": "theme", "version": "1.0", "title": "Green, high contrast"}',
    ":root {\n  --bg-app: #000000;\n  --text: #39ff14;\n}", mark("Theme")],
  panel: ['{"name": "today", "kind": "panel", "version": "1.0", "title": "Today\'s to-dos", "reads": ["todos"]}',
    '<ul id="list"></ul>\n<script>carlegid.db.list("todos").then((r) => ...)</script>', mark("Panel page (HTML)")],
  command: ['{"name": "standup", "kind": "command", "version": "1.0", "command": "standup"}',
    "Write my stand-up for {date} in {language}: {selection}", mark("Prompt template")],
  status: ['{"name": "context", "kind": "status", "version": "1.0", "title": "Model and context"}',
    "{model} · {context} · {time}", mark("Status-line template")],
};

/** A status segment's line with the values of now, drawn as in the top bar (plain text). @param {string} template */
export function statusPreview(template) {
  return el("div.mods-status-preview", { title: t("Preview") }, [
    el("span.mod-status-segment", { text: renderTemplate(template, currentValues()) })]);
}

/** A theme's card drawn with its own tokens: a surface, text, softer text and an accent button. @param {any} mod */
export function themePreview(mod) {
  return el("div.mods-preview", { style: previewStyle(mod.tokens || {}), "aria-hidden": "true" }, [
    el("span.mods-preview-text", { text: "Aa" }), el("span.mods-preview-soft", { text: "Aa" }),
    el("span.mods-preview-accent", { text: "Aa" })]);
}

/**
 * A panel's page on demand (its frame and bridge stop when hidden, or when the list is drawn again: `running`).
 * @param {any} client @param {any} mod @param {Set<() => void>} running
 */
export function panelPreview(client, mod, running) {
  const box = el("div.mods-panel-preview", { hidden: true });
  /** @type {(() => void) | null} */
  let stop = null;
  const button = el("button.button.small", { type: "button", text: t("Preview"), onclick: async () => {
    if (stop) {
      stop();
      running.delete(stop);
      stop = null;
      box.replaceChildren();
      box.hidden = true;
      button.textContent = t("Preview");
      return;
    }
    const { panelFrame } = await import("./interface_mods_panels.js");
    const shown = panelFrame(client, mod);
    stop = shown.stop;
    running.add(stop);
    box.replaceChildren(shown.frame);
    box.hidden = false;
    button.textContent = t("Hide the preview");
  } });
  return [button, box];
}

/** @param {HTMLElement} place @param {any} client */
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
  /** @type {Set<() => void>} the bridges of the panels previewed */
  const running = new Set();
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
    const [previewButton, previewBox] = mod.kind === "panel" ? panelPreview(client, mod, running) : [null, null];
    return el(`li.mods-item${mod.enabled ? ".enabled" : ""}`, {}, [
      mod.kind === "theme" ? themePreview(mod)
        : el("code.mods-kind", { text: mod.kind === "command" ? `/${mod.command}` : mod.kind === "status" ? "⋯" : "▤" }),
      el("div.mods-item-text", {}, [el("strong", { text: mod.title }),
        el("span.muted", { text: ` · ${mod.kind} ${mod.version}${mod.enabled ? ` · ${t("enabled")}` : ""}` }),
        mod.description ? el("div.muted", { text: mod.description }) : null,
        mod.kind === "command" ? el("div.muted.mods-template", { text: mod.template }) : null,
        mod.kind === "status" ? statusPreview(mod.template) : null, previewBox]),
      el("div.mods-item-actions", {}, [toggle, previewButton, remove])]);
  };
  /** @param {any} next */
  const render = (next) => {
    view = next;
    for (const stop of running) stop();
    running.clear();
    applyMods(client, view);
    list.replaceChildren(...(view.mods.length ? view.mods.map(item)
      : [el("li.muted", { text: t("No mods yet.") })]));
  };
  const kind = /** @type {HTMLSelectElement} */ (el("select.mods-kind-choice", { "aria-label": t("Kind") }, [
    el("option", { value: "theme", text: t("Theme") }), el("option", { value: "panel", text: t("Panel") }),
    el("option", { value: "command", text: t("Command") }), el("option", { value: "status", text: t("Status segment") })]));
  const manifest = /** @type {HTMLTextAreaElement} */ (el("textarea.mods-manifest", { rows: 2, spellcheck: "false",
    "aria-label": t("Manifest (JSON)") }));
  const content = /** @type {HTMLTextAreaElement} */ (el("textarea.mods-css", { rows: 5, spellcheck: "false" }));
  const statusHint = el("p.muted.mods-status-hint", { hidden: true,
    text: t("A status segment is one short line in the top bar, made only of values CarlEgid already knows: {values}",
      { values: VALUES.map((value) => `{${value}}`).join(" ") }) });
  const liveText = el("span.mod-status-segment");
  const livePreview = el("div.mods-status-preview", { hidden: true, title: t("Preview") }, [liveText]);
  const previewLive = () => {
    const status = kind.value === "status";
    livePreview.hidden = !status || !content.value.trim();
    if (status) liveText.textContent = renderTemplate(content.value.trim(), currentValues());
  };
  const examples = () => {
    const [manifestExample, contentExample, label] = KINDS[kind.value] || KINDS.theme;
    manifest.placeholder = manifestExample;
    content.placeholder = contentExample;
    content.setAttribute("aria-label", t(label));
    const status = kind.value === "status";
    content.rows = status ? 1 : 5;
    if (status) content.maxLength = MAX_TEMPLATE;
    else content.removeAttribute("maxlength");
    statusHint.hidden = !status;
    previewLive();
  };
  kind.addEventListener("change", examples);
  content.addEventListener("input", previewLive);
  examples();
  const save = el("button.button.small", { type: "button", text: t("Save the mod"), onclick: () => {
    let given;
    try { given = { ...JSON.parse(manifest.value || "{}"), kind: kind.value }; } catch (_) {
      showToast(t("The manifest is not valid JSON"), { error: true });
      return;
    }
    const body = kind.value === "theme" ? { manifest: given, css: content.value }
      : kind.value === "panel" ? { manifest: given, html: content.value }
        : { manifest: { ...given, template: content.value } };
    send(PATH, { method: "PUT", body }, t("Saved"));
  } });
  place.append(el("h3", { text: t("Mods") }),
    el("p.muted", { text: t("Made for this interface: themes of its design tokens (text readable on every surface), panels beside the chat that read only what they declare, \"/\" commands that send a prompt. The chat bar never changes.") }),
    list, el("details.mods-add", {}, [el("summary", { text: t("Add a mod") }), kind, manifest, content, statusHint,
      livePreview, save]));
  render(view);
}

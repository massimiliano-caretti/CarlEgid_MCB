// @ts-check
/**
 * The owner's base instructions and chat template of one model (UNS-13; engine/llm/catalogue/model_overrides.py):
 * an editor, "Save as a new version", "Back to default" and the saved versions (view one, make it active again).
 * Nothing is ever deleted: back to default only clears the active version. An Ollama model's template lives in a
 * local copy of the model (engine/llm/catalogue/ollama_template_copies.py): the copy a change replaces is deleted
 * only when the owner says yes, and the old ones stay listed with their own Remove (the model itself is never touched).
 */

import { mark, t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { confirmDialog } from "./dialog.js";
import { showToast } from "./toast.js";

const TITLES = { system_prompt: mark("Base instructions"), chat_template: mark("Chat template") };
const NOTES = {
  system_prompt: mark("Added to CarlEgid's own prompt for this model, after its rules: they cannot change permissions, confirmations or the sandbox. Empty by default."),
  llamacpp: mark("Used when llama.cpp starts this model the next time (llama-server --chat-template-file)."),
  renderer: mark("Ollama formats this model's prompt in its own code (RENDERER): a template saved here is kept but not used."),
  ollama: mark("Ollama takes no chat template in a request: the active template goes into a local copy of this model (same weights, nothing downloaded), used in its place. Write it in Ollama's syntax, like the model's own below. The model itself is never changed."),
  none: mark("This model's backend takes no chat template: a template saved here is kept but not used."),
};
const MONO = "font-family: var(--font-mono, monospace); min-height: 160px; width: 100%;";

function note(info, kind) {
  return kind === "system_prompt" ? NOTES.system_prompt : (NOTES[info.template_applies] || NOTES.none);
}

/** Asks, then deletes one old template copy of the model (never the model). True = deleted. */
async function removeCopy(client, model, name) {
  const yes = await confirmDialog(t("Remove the template copy?"),
    t("{name} is the local copy of {model} made for an earlier template. Only the copy is deleted from Ollama; {model} itself is not touched.",
      { name, model }), t("Remove"), true);
  if (!yes) return false;
  try {
    await client.request("/api/models/chat-options/copy/remove", { method: "POST", body: { model, name } });
    showToast(t("Removed"));
    return true;
  } catch (error) {
    showToast(error.message, { error: true });
    return false;
  }
}

/** What a chat template change did to the Ollama copy: an error said, the replaced copy offered for removal. */
async function afterCopy(client, model, copy) {
  if (!copy) return;
  if (copy.error) showToast(copy.error, { error: true });
  if (copy.replaced) await removeCopy(client, model, copy.replaced);
}

/** The template copies of an Ollama model: the one in use and the old ones, each with Remove. */
function copyRows(client, info, reload) {
  const copies = info.template_copy || {};
  const rows = [];
  if (copies.active) rows.push(el("p.muted", { text: t("In use: {name}", { name: copies.active }) }));
  for (const name of copies.old || []) {
    rows.push(el("div.model-option", {}, [
      el("div.model-option-main", {}, [el("div.model-option-name", { text: name }),
        el("div.model-option-meta", { text: t("An earlier template's copy, no longer used") })]),
      el("button.button.small", { text: t("Remove"), onclick: async () => { if (await removeCopy(client, info.model, name)) reload(); } }),
    ]));
  }
  return rows.length ? [el("h4", { text: t("Copies in Ollama") }), ...rows] : [];
}

/** A section editing one kind of override of info.model; reload() shows the saved state again. */
export function overrideEditor(client, info, kind, reload) {
  const entry = info.overrides?.[kind] || { active: null, text: "", versions: [] };
  const start = entry.active ? entry.text : (kind === "chat_template" ? info.default_template || "" : "");
  const text = el("textarea", { value: start, spellcheck: "false", style: kind === "chat_template" ? MONO : "width: 100%; min-height: 100px;",
    "aria-label": t(TITLES[kind]) });
  const state = el("p.muted", { text: entry.active ? t("Active: version {n}", { n: entry.active }) : t("Default: the model's own") });
  const call = async (path, method, body, done) => {
    let answer;
    try {
      answer = await client.request(path, { method, body });
      showToast(done);
    } catch (error) {
      showToast(error.message, { error: true });
      return;
    }
    await afterCopy(client, info.model, answer?.template_copy);
    reload();
  };
  const save = el("button.button.primary.small", { text: t("Save as a new version"),
    onclick: () => call("/api/models/chat-options", "PUT", { model: info.model, kind, text: text.value }, t("Saved")) });
  const reset = el("button.button.small", { text: t("Back to default"), disabled: !entry.active,
    title: t("The saved versions stay: you can make any of them active again"),
    onclick: () => call("/api/models/chat-options/restore", "POST", { model: info.model, kind, version: null }, t("Back to default")) });
  const versions = (entry.versions || []).map((version) => el("div.model-option", {}, [
    el("div.model-option-main", {}, [
      el("div.model-option-name", { text: t("Version {n}", { n: version.version }) + (version.version === entry.active ? ` · ${t("active")}` : "") }),
      el("div.model-option-meta", { text: `${version.saved_at || ""} · ${t("{n} characters", { n: version.chars })}` }),
    ]),
    el("button.button.small", { text: t("View"), onclick: async () => {
      try {
        const found = await client.request(`/api/models/chat-options/version?name=${encodeURIComponent(info.model)}&kind=${kind}&version=${version.version}`);
        text.value = found.text;
      } catch (error) { showToast(error.message, { error: true }); }
    } }),
    version.version === entry.active ? null : el("button.button.small", { text: t("Make active"),
      onclick: () => call("/api/models/chat-options/restore", "POST", { model: info.model, kind, version: version.version }, t("Version {n} active", { n: version.version })) }),
  ]));
  return el("section.chat-options-section", {}, [
    el("h3", { text: t(TITLES[kind]) }),
    el("p.muted", { text: t(note(info, kind)) }),
    state, text,
    el("div", { style: "display: flex; gap: 8px; margin: 8px 0;" }, [save, reset]),
    ...(versions.length ? [el("h4", { text: t("Saved versions") }), ...versions] : []),
    ...(kind === "chat_template" ? copyRows(client, info, reload) : []),
  ]);
}

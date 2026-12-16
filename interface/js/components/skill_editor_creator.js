/**
 * The Skill Creator and the import of a skill (SKC-1), dialogs of the Skills page and of the Memory panel's skills tab
 * (the owner's). A skill is a folder in the open Agent Skills standard: SKILL.md (name, description, instructions)
 * plus optional references/, scripts/, assets/.
 *
 *   openSkillCreator   where (~/.agents/skills by default), name (normalised when the field is left), description,
 *                      instructions from a template, optional extra files; the engine checks the draft strictly
 *                      (engine/memory/skill_spec.py) CHECK_DELAY_MS after the typing stops and shows what the model
 *                      would see; Create writes a NEW folder (never over an existing skill)
 *   openSkillImport    a local folder or .skill / .zip archive: checked first (files, sizes, licence, problems),
 *                      then written as a new folder; a taken name needs a new one; its scripts are never run
 */

import { mark, t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { el } from "../utils/dom.js";
import { fieldError } from "../utils/field_error.js";
import { openDialog } from "./dialog.js";
import { showToast } from "./toast.js";
import { skillEditorApi } from "./skill_editor_api.js";
import { CHECK_DELAY_MS, issueText, loadStyle } from "./skill_editor.js";
import { reviewPanel } from "./skill_install_review.js";

export const LOCATION_LABELS = {
  home_agents: mark("Home: every agent tool"), home_claude: mark("Home: Claude Code"),
  project_agents: mark("Project: every agent tool"), project_claude: mark("Project: Claude Code"),
};

/** The standard name closest to a typed one (engine/memory/skill_spec.py normalize_name). */
export function normalizeName(text) {
  const name = String(text || "").trim().toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "");
  return name.slice(0, 64).replace(/-+$/, "");
}

export function formatSize(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

/** A <select> of the locations (the default one chosen). */
export function locationSelect(locations) {
  const select = el("select", { "aria-label": t("Where to save it") }, locations.map((item) => el("option", {
    value: item.id, selected: item.default, text: `${t(LOCATION_LABELS[item.id] || item.id)} — ${item.path}`,
  })));
  select.value = (locations.find((item) => item.default) || locations[0] || {}).id || "";
  return select;
}

/** The errors and warnings of a check as list items. */
export function issueItems(found) {
  return [...(found.errors || []).map((item) => el("li.error", { text: issueText(item) })),
    ...(found.warnings || []).map((item) => el("li.warning", { text: issueText(item) }))];
}

function field(label, input, hint) {
  return el("label.form-field", {}, [el("span", { text: label }), input, hint || null]);
}

async function prepare(client, conversationId) {
  await Promise.all([loadStyle(), loadPageCatalog("skills")]);
  return skillEditorApi.locations(client, conversationId);
}

/** The creator dialog. onCreated(result) after a skill is written. checkDelayMs: the live check's pause. */
export async function openSkillCreator(client, { conversationId = null, onCreated, checkDelayMs = CHECK_DELAY_MS } = {}) {
  let places;
  try { places = await prepare(client, conversationId); } catch (error) {
    showToast(error.message, { error: true });
    return null;
  }
  const { body, footer, close } = openDialog({ title: t("New skill"), wide: true });
  const inputs = {
    location: locationSelect(places.locations),
    name: el("input", { spellcheck: false, placeholder: "my-skill", "aria-label": t("Name") }),
    description: el("textarea", { rows: 3, "aria-label": t("Description") }),
    body: el("textarea.skill-editor-body", { spellcheck: false, value: places.template, "aria-label": t("Instructions (SKILL.md)") }),
  };
  const folder = el("span.skill-editor-hint");
  const count = el("span.skill-editor-count", { text: t("{count} characters", { count: 0 }) });
  const files = el("div.skill-creator-files");
  const status = el("p.skill-creator-status");
  const issues = el("ul.skill-editor-issues");
  const view = el("pre.skill-editor-view");
  const tokens = el("span.skill-editor-tokens");
  const create = el("button.button.primary", { text: t("Create the skill"), disabled: true });
  const extra = [];                                    // [{path, content, row}]

  const fields = () => ({
    location: inputs.location.value, conversation_id: conversationId, name: inputs.name.value.trim(),
    description: inputs.description.value, body: inputs.body.value,
    files: Object.fromEntries(extra.filter((item) => item.path.value.trim())
      .map((item) => [item.path.value.trim(), item.content.value])),
  });

  // The live check: one per pause in the typing, an older answer dropped
  let sequence = 0;
  let timer = null;
  const check = async () => {
    const mine = ++sequence;
    view.classList.add("stale");
    let found;
    try { found = await skillEditorApi.draft(client, fields()); } catch (error) {
      if (mine === sequence) issues.replaceChildren(el("li.error", { text: error.message }));
      return;
    }
    if (mine !== sequence) return;
    view.classList.remove("stale");
    view.textContent = found.section || "";
    tokens.textContent = found.section ? t("About {tokens} tokens when it is the best match", { tokens: found.tokens }) : "";
    folder.textContent = found.name ? t("Folder: {path}", { path: found.path }) : "";
    issues.replaceChildren(...issueItems(found));
    const ok = !found.errors.length;
    status.textContent = ok ? t("Follows the Agent Skills standard") : "";
    status.classList.toggle("ok", ok);
    create.disabled = !ok;
  };
  const changed = () => {
    count.textContent = t("{count} characters", { count: inputs.description.value.length });
    create.disabled = true;
    clearTimeout(timer);
    timer = setTimeout(check, checkDelayMs);
  };
  for (const input of Object.values(inputs)) input.addEventListener("input", changed);
  inputs.location.addEventListener("change", changed);
  inputs.name.addEventListener("blur", () => {
    const normal = normalizeName(inputs.name.value);
    if (normal && normal !== inputs.name.value) { inputs.name.value = normal; changed(); }
  });

  const addFile = (path = "references/", content = "") => {
    const item = { path: el("input", { value: path, spellcheck: false, placeholder: t("Path, for example references/guide.md"), "aria-label": t("Path, for example references/guide.md") }),
      content: el("textarea", { value: content, rows: 4, spellcheck: false, "aria-label": t("Extra files") }) };
    item.row = el("div.skill-creator-file", {}, [
      el("div.skill-creator-file-head", {}, [item.path, el("button.button.small", { text: t("Remove"), onclick: () => {
        extra.splice(extra.indexOf(item), 1);
        item.row.remove();
        changed();
      } })]),
      item.content,
    ]);
    item.path.addEventListener("input", changed);
    item.content.addEventListener("input", changed);
    extra.push(item);
    files.append(item.row);
    return item;
  };

  body.append(el("div.skill-editor", {}, [
    el("p.skill-editor-note", { text: t("A skill is a folder with a SKILL.md file in the open Agent Skills standard: Claude Code, Codex, Copilot and other tools read it as it is.") }),
    el("div.skill-editor-form", {}, [
      field(t("Where to save it"), inputs.location),
      field(t("Name"), inputs.name, el("span.skill-editor-hint", { text: t("Lowercase letters, digits and hyphens; it becomes the folder name") })),
      folder,
      field(t("Description"), inputs.description, el("span.skill-editor-hint", { text: t("What the skill does and when to use it, in the third person: the model reads only this to decide") })),
      count,
      field(t("Instructions (SKILL.md)"), inputs.body),
      el("div.skill-creator-files-head", {}, [el("span", { text: t("Extra files") }),
        el("button.button.small", { text: t("Add a file"), onclick: () => { addFile(); changed(); } })]),
      files,
    ]),
    el("div.skill-editor-side", {}, [status, issues, el("h4.skill-editor-view-title", { text: t("What the model sees") }), view, tokens]),
  ]));

  create.addEventListener("click", async () => {
    if (!inputs.name.value.trim()) return fieldError(inputs.name, t("The name is needed"));
    create.disabled = true;
    try {
      const result = await skillEditorApi.create(client, fields());
      showToast(t("Skill created: {path}", { path: result.path }));
      onCreated?.(result);
      close();
    } catch (error) {
      showToast(error.message, { error: true });
      create.disabled = false;
    }
  });
  footer.append(el("button.button", { text: t("Cancel"), onclick: close }), create);
  await check();
  return { close, check, inputs, addFile, create };
}

/** The import dialog. onImported(result) after a skill is written. */
export async function openSkillImport(client, { conversationId = null, onImported, onCatalog } = {}) {
  let places;
  try { places = await prepare(client, conversationId); } catch (error) {
    showToast(error.message, { error: true });
    return null;
  }
  const { body, footer, close } = openDialog({ title: t("Import a skill"), wide: true });
  const path = el("input", { spellcheck: false, placeholder: t("Path of a skill folder or of a .skill / .zip archive"),
    "aria-label": t("Path of a skill folder or of a .skill / .zip archive") });
  const location = locationSelect(places.locations);
  const name = el("input", { spellcheck: false, placeholder: t("New name (optional)"), "aria-label": t("New name (optional)") });
  const preview = el("div.skill-import-preview");
  const importButton = el("button.button.primary.skill-gated", { text: t("Import"), disabled: true });
  let panel = null;
  let blocked = true;
  const request = (extra = {}) => ({ path: path.value.trim(), location: location.value, conversation_id: conversationId,
    name: normalizeName(name.value), ...extra });
  const sync = () => {
    importButton.disabled = blocked || !panel || !panel.accepted();
    importButton.textContent = panel?.needed ? t("Accept and import") : t("Import");
  };
  const reset = () => { panel = null; blocked = true; sync(); };
  for (const input of [path, name]) input.addEventListener("input", reset);
  location.addEventListener("change", reset);

  const inspect = async () => {
    if (!path.value.trim()) return fieldError(path, t("Path of a skill folder or of a .skill / .zip archive"));
    let found;
    try { found = await skillEditorApi.importSkill(client, request(), true); } catch (error) {
      preview.replaceChildren(el("ul.skill-editor-issues", {}, [el("li.error", { text: error.message })]));
      return;
    }
    blocked = Boolean(found.errors.length || found.exists);
    panel = reviewPanel(found.review, sync);
    preview.replaceChildren(...previewOf(found).filter(Boolean), ...(blocked || !panel.node ? [] : [panel.node]));
    sync();
  };
  importButton.addEventListener("click", async () => {
    if (blocked || !panel || !panel.accepted()) return;
    importButton.disabled = true;
    try {
      const result = await skillEditorApi.importSkill(client, request(panel.needed ? { accept_review: panel.digest } : {}), false);
      showToast(t("Imported: {path}", { path: result.path }));
      onImported?.(result);
      close();
    } catch (error) {
      showToast(error.message, { error: true });
      sync();
    }
  });
  const toCatalog = onCatalog ? el("div.skill-import-catalog", {}, [
    el("span", { text: t("Looking for published skills (Anthropic's and others)? They are in Official repositories.") }),
    el("button.button.small", { text: t("Open the official repositories"), onclick: () => { close(); onCatalog(); } }),
  ]) : null;
  body.append(el("div.skill-import", {}, [
    toCatalog,
    el("p.skill-editor-note", { text: t("The scripts of an imported skill are written, never run: read them before using the skill.") }),
    field(t("Path of a skill folder or of a .skill / .zip archive"), path),
    field(t("Where to save it"), location),
    field(t("New name (optional)"), name),
    preview,
  ]));
  footer.append(el("button.button", { text: t("Cancel"), onclick: close }),
    el("button.button", { text: t("Check"), onclick: inspect }), importButton);
  return { close, inspect, path, name, importButton };
}

/** What an import (or a catalog's skill) holds: name, licence, files with their sizes, the check's problems. */
export function previewOf(found) {
  return [
    el("div.skill-import-head", {}, [el("strong", { text: found.name }),
      el("span.skill-editor-path", { text: found.target || "" })]),
    found.description ? el("p.skill-editor-hint", { text: found.description }) : null,
    licenseBadge(found.license),
    el("p.skill-editor-hint", { text: t("Files: {count}", { count: found.files.length }) + ` · ${formatSize(found.total_bytes)}` }),
    el("ul.skill-import-files", {}, found.files.map((file) => el("li", { text: `${file.path} · ${formatSize(file.size)}` }))),
    found.exists ? el("p.skill-folder-error", { text: t("A skill with this name is already there: choose a new name") }) : null,
    !found.errors.length && !found.exists ? el("p.skill-creator-status.ok", { text: t("Follows the Agent Skills standard") }) : null,
    el("ul.skill-editor-issues", {}, issueItems(found)),
  ];
}

const OPEN_LICENSES = /\b(apache|mit|bsd|gpl|lgpl|agpl|mpl|cc0|cc-by|isc|unlicense|epl|zlib)\b/i;

/** The licence, plain: an open-source one as it is, anything else (proprietary, unknown) marked to be read. */
export function licenseBadge(license, url = "") {
  const open = OPEN_LICENSES.test(license || "") && !/proprietary/i.test(license || "");
  const text = !license ? t("No license stated") : open ? license : t("Not open source: read the license ({license})", { license });
  const badge = el(`span.skill-license${open ? ".open" : ".restricted"}`, { text });
  return url ? el("a.skill-license-link", { href: url, target: "_blank", rel: "noopener noreferrer" }, [badge]) : badge;
}

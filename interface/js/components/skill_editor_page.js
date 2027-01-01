/**
 * The Skills page (SKC-1), opened from the sidebar's "Skills": a wide panel with two tabs.
 *
 *   Installed               every skill CarlEgid can use: the learned ones (CarlEgid's store, the user's own) and, for
 *                           the owner, the SKILL.md folders of the open project, of the home (~/.agents, ~/.claude,
 *                           ~/.github), of the plugins and the built-in ones, each with its source and its verdict
 *                           against the Agent Skills standard; a search box (name and description, as you type);
 *                           Edit / Show (the skills editor), Export (the standard .zip), New skill, Import
 *   Official repositories   the configured GitHub repositories' skills, loaded only on request
 *                           (skill_editor_catalog.js)
 *
 * Loaded on the first click (never by index.html), with its stylesheet and translations.
 */

import { t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { downloadBlob, el } from "../utils/dom.js";
import { openDialog } from "./dialog.js";
import { showToast } from "./toast.js";
import { skillEditorApi } from "./skill_editor_api.js";
import { SOURCE_LABELS, loadStyle, openSkillEditor } from "./skill_editor.js";
import { openSkillCreator, openSkillImport } from "./skill_editor_creator.js";
import { renderCatalog } from "./skill_editor_catalog.js";

/** The verdict badge of a skill folder: standard, or what is off first. */
export function specBadge(row) {
  if (row.error) return el("span.skill-spec.bad", { text: t("Not used: {error}", { error: row.error }) });
  const spec = row.spec;
  if (!spec) return null;
  if (!spec.standard) return el("span.skill-spec.bad", { text: t("Not standard: {error}", { error: spec.first }), title: spec.first });
  return el(`span.skill-spec.ok${spec.warnings ? ".advice" : ""}`, {
    text: spec.warnings ? t("Standard, {count} suggestions", { count: spec.warnings }) : t("Follows the standard"),
    title: spec.warnings ? spec.first : null });
}

function row({ name, description, meta, badges, actions, search }) {
  return el("div.memory-item.skill-row", { "data-search": search.toLowerCase() }, [
    el("div.memory-item-header", {}, [...badges, el("span.memory-item-name", { text: name }),
      el("div.memory-item-actions", {}, actions)]),
    description ? el("div.memory-item-description", { text: description }) : null,
    meta ? el("div.memory-item-meta", { text: meta }) : null,
  ]);
}

async function exportFolder(client, skill, conversationId) {
  try {
    downloadBlob(await skillEditorApi.exportFolder(client, skill.path, conversationId), `${skill.name}.zip`);
  } catch (error) {
    showToast(error.message, { error: true });
  }
}

/** Fills the Installed tab; returns its search box and list (the tests read them). */
export async function renderInstalled(client, box, { conversationId = null, stillOn = () => true, onCatalog = null } = {}) {
  const refresh = () => renderInstalled(client, box, { conversationId, stillOn, onCatalog });
  const [learned, folders] = await Promise.all([
    client.request("/api/skills").catch(() => []),
    skillEditorApi.folders(client, conversationId).catch((error) => ({ enabled: false, skills: [], denied: error.status === 403 })),
  ]);
  if (!stillOn()) return null;
  const owner = !folders.denied;
  const list = el("div.skill-list");
  const edit = (ref) => openSkillEditor(client, ref, { onSaved: refresh });
  for (const skill of learned) {
    list.append(row({ name: skill.name, description: skill.description, meta: skill.file_path,
      search: `${skill.name} ${skill.description}`,
      badges: [el("span.memory-type", { text: t(SOURCE_LABELS.carlegid) })],
      actions: [
        el("button.button.small", { text: t("Edit"), onclick: () => edit({ kind: "learned", id: skill.id }) }),
        el("button.button.small", { text: t("Export"), title: t("Export as a SKILL.md folder (zip)"), onclick: async () => {
          try {
            downloadBlob(await client.exportSkillFolder(skill.id), `${skill.name.replace(/_/g, "-")}.zip`);
          } catch (error) { showToast(error.message, { error: true }); }
        } }),
      ] }));
  }
  for (const skill of folders.skills || []) {
    list.append(row({ name: skill.name, description: skill.description, meta: skill.path,
      search: `${skill.name} ${skill.description}`,
      badges: [el("span.memory-type", { text: t(SOURCE_LABELS[skill.source] || skill.source) }), specBadge(skill)].filter(Boolean),
      actions: [
        el("button.button.small", { text: skill.editable ? t("Edit") : t("Show"),
          onclick: () => edit({ kind: "file", path: skill.path, conversation_id: conversationId }) }),
        el("button.button.small", { text: t("Export"), title: t("Export as a standard skill (.zip)"), disabled: !skill.spec?.standard,
          onclick: () => exportFolder(client, skill, conversationId) }),
        ...(owner && skill.editable ? [el("button.button.small", { text: t("Test and improve"),
          title: t("Test cases with and without the skill, review, improve, and its description's trigger"),
          onclick: () => import("./skill_evals.js").then((m) => m.openSkillEvals(client, { path: skill.path, conversation_id: conversationId })) })] : []),
      ] }));
  }
  const search = el("input.skill-search", { type: "search", placeholder: t("Search skills"), "aria-label": t("Search skills") });
  const count = el("span.skill-editor-hint");
  const total = list.children.length;
  const filter = () => {
    const words = search.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
    let shown = 0;
    for (const item of list.children) {
      item.hidden = !words.every((word) => (item.dataset?.search || item.getAttribute("data-search") || "").includes(word));
      if (!item.hidden) shown += 1;
    }
    count.textContent = t("{shown} of {count} skills", { shown, count: total });
  };
  search.addEventListener("input", filter);
  const actions = owner ? [
    el("button.button.primary", { text: t("New skill"), onclick: () => openSkillCreator(client, { conversationId, onCreated: refresh }) }),
    el("button.button", { text: t("Import a skill"), onclick: () => openSkillImport(client, { conversationId, onImported: refresh, onCatalog }) }),
  ] : [];
  box.replaceChildren(
    el("div.skill-page-toolbar", {}, [search, count, ...actions]),
    total ? list : el("p.muted", { text: t("No skills yet: they are created automatically when a complex task succeeds.") }),
  );
  filter();
  return { search, list };
}

/** Opens the page. conversationId: the open chat (its project's skills folders are listed too). */
export async function openSkillsPage(client, { conversationId = null, tab = "installed" } = {}) {
  await Promise.all([loadStyle(), loadPageCatalog("skills")]);
  const { body, footer, close } = openDialog({ title: t("Skills"), wide: true });
  const tabs = el("div.tabs.skill-page-tabs", { role: "tablist" });
  const content = el("div.skill-page-content");
  body.append(tabs, content);
  let current = null;
  const show = async (name, { autoLoad = false } = {}) => {
    current = name;
    for (const button of tabs.children) button.classList.toggle("active", button.dataset.tab === name);
    const box = el("div.skill-page");
    content.replaceChildren(box);
    if (name === "catalog") {
      // the installed skills' names, so the catalog marks them; a failure only leaves every row installable
      const found = await skillEditorApi.folders(client, conversationId).catch(() => ({ skills: [] }));
      if (current !== name) return;
      // CarlEgid's own built-in skills do not count: the published one of the same name may still be installed
      const installed = new Set((found.skills || []).filter((skill) => skill.source !== "builtin").map((skill) => skill.name));
      renderCatalog(client, box, { conversationId, installed, autoLoad });
      return;
    }
    try {
      await renderInstalled(client, box, { conversationId, stillOn: () => current === name,
        onCatalog: () => show("catalog", { autoLoad: true }) });
    } catch (error) {
      showToast(error.message, { error: true });
    }
  };
  for (const [name, label] of [["installed", t("Installed")], ["catalog", t("Official repositories")]]) {
    const button = el("button.tab", { text: label, role: "tab", onclick: () => show(name) });
    button.dataset.tab = name;
    tabs.append(button);
  }
  footer.append(el("button.button", { text: t("Close"), onclick: close }));
  await show(tab);
  return { close, show, body: content, tabs };
}

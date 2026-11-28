/**
 * Shared project assistant: the memory of a project (facts, decisions, conventions) shared
 * by all its members, shown in the project dialog.
 *
 *   owner    turns the shared assistant on/off, edits the entries, sets the members' roles
 *   editor   edits the entries (CarlEgid can also save to them with remember_for_project)
 *   viewer   reads them
 *
 * Personal memories stay private: they are never shown here.
 */

import { mark, t } from "../i18n/index.js";
import { clear, el, icon } from "../utils/dom.js";
import { ICONS } from "../utils/icons.js";
import { showToast } from "./toast.js";
import { fieldError } from "../utils/field_error.js";

const KIND_LABELS = { fact: mark("fact"), decision: mark("decision"), convention: mark("convention") };
const ROLE_LABELS = { editor: mark("Editor"), viewer: mark("Viewer") };

/**
 * @param {HTMLElement} container where the section is appended
 * @param {EngineClient} client
 * @param {object} project the project (own or shared with the user)
 */
export async function renderProjectMemory(container, client, project) {
  const base = `/api/projects/${encodeURIComponent(project.id)}`;
  const section = el("div.project-memory");
  container.append(
    el("h3", { text: t("Shared project memory") }),
    el("p.muted", { text: t("Facts, decisions and conventions of the project, shared by all its members and given to CarlEgid in every chat of the project. Personal memories stay private.") }),
    section,
  );

  const refresh = async () => {
    let state;
    try { state = await client.request(`${base}/shared-memory`); }
    catch (error) { section.replaceChildren(el("p.error-box", { text: error.message })); return; }
    clear(section);
    if (state.is_owner) {
      const toggle = el("input", { type: "checkbox", checked: state.enabled });
      toggle.addEventListener("change", async () => {
        try { await client.request(`${base}/shared-memory/settings`, { method: "PUT", body: { enabled: toggle.checked } }); refresh(); }
        catch (error) { showToast(error.message, { error: true }); toggle.checked = !toggle.checked; }
      });
      section.append(el("label.checkbox-row", {}, [toggle, t("Shared assistant: a project memory for all the members")]));
    } else if (!state.enabled) {
      section.append(el("p.muted", { text: t("The owner has not turned on the shared assistant for this project.") }));
    }
    if (!state.enabled) return;
    if (!state.entries.length) section.append(el("p.muted", { text: t("No shared memory yet.") }));
    for (const entry of state.entries) section.append(entryView(entry, state.can_edit));
    if (state.can_edit) section.append(addForm());
    else section.append(el("p.muted", { text: t("You can read the shared memory; only the owner and the editors change it.") }));
    if (state.is_owner) renderRoles();
  };

  const entryView = (entry, canEdit) => {
    const content = el("div.memory-item-content", { text: entry.content });
    const actions = canEdit ? el("div.memory-item-actions", {}, [
      el("button.icon-button", { title: t("Edit"), "aria-label": t("Edit"), onclick: () => editEntry(entry, content) }, [icon(ICONS.edit)]),
      el("button.icon-button", {
        title: t("Remove"), "aria-label": t("Remove"),
        onclick: async () => {
          try { await client.request(`${base}/shared-memory/${encodeURIComponent(entry.id)}`, { method: "DELETE" }); refresh(); }
          catch (error) { showToast(error.message, { error: true }); }
        },
      }, [icon(ICONS.trash)]),
    ]) : null;
    return el("div.memory-item", {}, [
      el("div.memory-item-header", {}, [
        el("span.memory-type", { text: t(KIND_LABELS[entry.kind] || entry.kind) }),
        el("span.memory-item-name", { text: entry.description }),
        entry.author_name ? el("span.muted", { text: entry.author_name }) : null,
        actions,
      ]),
      content,
    ]);
  };

  const editEntry = (entry, content) => {
    const area = el("textarea", { value: entry.content, rows: 3 });
    const save = el("button.button.small.primary", {
      text: t("Save"),
      onclick: async () => {
        try {
          await client.request(`${base}/shared-memory/${encodeURIComponent(entry.id)}`, { method: "PATCH", body: { content: area.value } });
          refresh();
        } catch (error) { showToast(error.message, { error: true }); }
      },
    });
    content.replaceChildren(area, el("div.form-row", {}, [save, el("button.button.small", { text: t("Cancel"), onclick: refresh })]));
  };

  const addForm = () => {
    const kind = el("select", { "aria-label": t("Kind") },
      Object.entries(KIND_LABELS).map(([value, label]) => el("option", { value, text: t(label) })));
    const description = el("input", { placeholder: t("Short title, e.g. Citation style") });
    const content = el("textarea", { rows: 2, placeholder: t("What everybody in the project should know") });
    const add = el("button.button.small", {
      text: t("Add"),
      onclick: async () => {
        if (!content.value.trim()) return fieldError(content, t("Write the content"));
        try {
          await client.request(`${base}/shared-memory`, { method: "POST", body: { kind: kind.value, description: description.value, content: content.value } });
          refresh();
        } catch (error) { showToast(error.message, { error: true }); }
      },
    });
    return el("div.form-grid", {}, [el("div.form-row", {}, [kind, description]), content, add]);
  };

  /** Owner: who of the members may edit the shared memory. */
  const renderRoles = async () => {
    let members = [];
    let roles = {};
    try {
      [members, roles] = await Promise.all([client.request(`${base}/members`), client.request(`${base}/member-roles`)]);
    } catch (_) { return; }
    if (!members.length) return;
    const list = el("div");
    for (const member of members) {
      const select = el("select", { "aria-label": t("Role") }, Object.entries(ROLE_LABELS)
        .map(([value, label]) => el("option", { value, text: t(label), selected: (roles[member.id] || "editor") === value })));
      select.addEventListener("change", async () => {
        try { await client.request(`${base}/members/${encodeURIComponent(member.id)}/role`, { method: "PUT", body: { role: select.value } }); }
        catch (error) { showToast(error.message, { error: true }); }
      });
      list.append(el("div.form-row", {}, [el("span", { text: `${member.display_name} (@${member.username})` }), select]));
    }
    section.append(el("p.muted", { text: t("Roles of the members for the shared memory:") }), list);
  };

  await refresh();
}

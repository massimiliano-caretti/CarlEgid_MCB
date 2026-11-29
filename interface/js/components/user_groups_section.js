// @ts-check
/**
 * FEAT-19: Settings > Users and network > Groups (owner only; engine/api/routes/system/user_groups.py): groups of
 * accounts and what each may use. A group that limits nothing changes nothing; once a group of an account lists some
 * models (or tool groups), that account may use only what its groups list. The owner is never limited. Loaded on the
 * section's first opening.
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { confirmDialog } from "./dialog.js";
import { showToast } from "./toast.js";

/** @param {string} label @param {string[]} values @param {string[]} chosen @param {(v: string) => string} [name] */
function checks(label, values, chosen, name = (value) => value) {
  const boxes = values.map((value) => {
    const box = /** @type {HTMLInputElement} */ (el("input", { type: "checkbox", value }));
    box.checked = chosen.includes(value);
    return { box, row: el("label.checkbox-row", {}, [box, el("span", { text: name(value) })]) };
  });
  return {
    node: el("fieldset.group-checks", {}, [el("legend", { text: label }), ...boxes.map((item) => item.row)]),
    value: () => boxes.filter((item) => item.box.checked).map((item) => item.box.value),
  };
}

/** @param {HTMLElement} box @param {any} client */
export async function renderUserGroups(box, client) {
  const content = el("div");
  box.append(el("p.muted", { text: t("A group limits only what it lists: with no model ticked, its members keep every model (the same for the tool groups). An account in several groups may use what any of them allows. You are never limited.") }), content);
  const draw = async () => {
    let view;
    try {
      view = await client.request("/api/groups");
    } catch (error) {
      content.replaceChildren(el("p.error-box", { text: /** @type {Error} */ (error).message }));
      return;
    }
    const people = view.users.filter((/** @type {any} */ user) => !user.owner);
    const nameOf = (/** @type {string} */ id) => view.users.find((/** @type {any} */ user) => user.id === id)?.name || id;
    const name = /** @type {HTMLInputElement} */ (el("input.input", { placeholder: t("Name of the new group"), maxlength: 60 }));
    const add = el("button.button.small", { type: "button", text: t("Add a group"), onclick: async () => {
      try { await client.request("/api/groups", { method: "POST", body: { name: name.value.trim() } }); draw(); }
      catch (error) { showToast(/** @type {Error} */ (error).message, { error: true }); }
    } });
    content.replaceChildren(
      ...view.groups.map((/** @type {any} */ group) => {
        const members = checks(t("Members"), people.map((/** @type {any} */ user) => user.id), group.members, nameOf);
        const models = checks(t("Models it may use"), view.models, group.grants.model || []);
        const tools = checks(t("Tool groups it may use"), view.tool_groups, group.grants.tool_group || []);
        const save = el("button.button.small.primary", { type: "button", text: t("Save"), onclick: async () => {
          try {
            await client.request(`/api/groups/${encodeURIComponent(group.id)}`, { method: "PUT", body: {
              members: members.value(), grants: { model: models.value(), tool_group: tools.value() } } });
            showToast(t("Group {name} saved", { name: group.name }));
          } catch (error) { showToast(/** @type {Error} */ (error).message, { error: true }); }
        } });
        const remove = el("button.button.small", { type: "button", text: t("Delete"), onclick: async () => {
          if (!await confirmDialog(t("Delete the group {name}?", { name: group.name }), t("Its members keep their accounts; the limits of this group stop at once."), t("Delete"), true)) return;
          try { await client.request(`/api/groups/${encodeURIComponent(group.id)}`, { method: "DELETE" }); draw(); }
          catch (error) { showToast(/** @type {Error} */ (error).message, { error: true }); }
        } });
        return el("details.memory-item", {}, [el("summary", { text: `${group.name} · ${t("{count} members", { count: group.members.length })}` }),
          members.node, models.node, tools.node, el("div.training-buttons", {}, [save, remove])]);
      }),
      view.groups.length ? null : el("p.muted", { text: t("No group yet.") }),
      el("div.form-row", {}, [name, add]));
  };
  await draw();
}

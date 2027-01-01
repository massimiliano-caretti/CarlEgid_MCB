/**
 * Permission preset and toolbox of a project, in the project dialog (engine/agents/tool_choice/toolbox.py).
 *
 *   Preset    "Analysis only", "Sandboxed coding", "Coding + Git", "Personal automation": a bundle of the existing
 *             switches (read-only tools, computer access off, approve-all ignored, network for the project's tests)
 *   Toolbox   per tool group: allowed / forbidden (e.g. git and Python allowed, email forbidden); with any group
 *             allowed, only the allowed groups are offered to the model
 *
 * Confirmations for sending, pushing, deleting and the other external or destructive actions are never removed by a
 * preset or a toolbox: the note says so. The catalog (presets and groups) comes from the engine; until it arrives the
 * section sends nothing (value() = null), so saving the dialog never clears a toolbox it did not show.
 * openChatToolboxDialog: the same groups for one chat (I217 M4), no preset; the engine only lets it narrow its
 * project's rules.
 */

import { mark, t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { openDialog } from "./dialog.js";
import { showToast } from "./toast.js";

const STATES = [["", mark("default")], ["allow", mark("allowed")], ["deny", mark("forbidden")]];

function parseToolbox(raw) {
  try {
    const data = typeof raw === "string" && raw ? JSON.parse(raw) : raw || {};
    return { allow: Array.isArray(data.allow) ? data.allow : [], deny: Array.isArray(data.deny) ? data.deny : [] };
  } catch (_) {
    return { allow: [], deny: [] };
  }
}

/** Text of a preset's switches ("read-only tools · no approve-all · tests offline"). */
export function presetSummary(preset) {
  if (!preset) return "";
  const parts = [];
  if (preset.read_only) parts.push(t("read-only tools"));
  if (preset.computer_access === false) parts.push(t("no computer access"));
  if (preset.full_access === false) parts.push(t("approve-all ignored"));
  if (preset.network === true) parts.push(t("tests with network"));
  if (preset.network === false) parts.push(t("tests offline"));
  if (preset.deny?.length) parts.push(t("forbidden: {groups}", { groups: preset.deny.join(", ") }));
  if (preset.allow?.length) parts.push(t("allowed: {groups}", { groups: preset.allow.join(", ") }));
  return parts.join(" · ");
}

/**
 * Builds the section.
 * @param {EngineClient} client
 * @param {object|null} project the project being edited (null = new project), or the chat (presets false)
 * @param {{ presets?: boolean }} options presets false: the tool groups only (a chat's own toolbox)
 * @returns {{ element: HTMLElement, value: () => ({tool_preset: string, toolbox: object}|null), ready: Promise }}
 */
export function projectToolboxFields(client, project, { presets = true } = {}) {
  const stored = parseToolbox(project?.toolbox);
  const preset = el("select", {}, [el("option", { value: "", text: t("No preset") })]);
  const presetInfo = el("p.muted.toolbox-preset-info");
  const groups = el("div.toolbox-groups");
  const selects = new Map();
  let catalog = null;

  const element = el("div.project-toolbox", {}, [
    presets ? el("h3", { text: t("Permissions and tools") }) : null,
    presets ? el("label.form-field", {}, [t("Permission preset"), preset]) : null,
    presets ? presetInfo : null,
    el("p.muted", { text: presets ? t("Tool groups: allowed or forbidden for the chats of this project. With any group allowed, only the allowed groups are offered.")
      : t("Tool groups allowed or forbidden in this chat only, on top of its project's rules: a chat can only narrow them.") }),
    groups,
    el("p.muted.toolbox-note", { text: t("Confirmations for sending, pushing, deleting and other external actions are never removed by a preset or a toolbox.") }),
  ]);

  const describe = () => {
    const chosen = catalog?.presets.find((item) => item.key === preset.value);
    presetInfo.textContent = chosen ? `${t(chosen.description)} (${presetSummary(chosen)})` : "";
  };
  preset.addEventListener("change", describe);

  // Never throws while the dialog is built: a client without the route (older engine, tests) only hides the groups
  const ready = Promise.resolve().then(() => client.request("/api/projects/toolbox/catalog")).then((data) => {
    catalog = data;
    data.presets.forEach((item) => preset.append(el("option", {
      value: item.key, text: t(item.label), selected: item.key === (project?.tool_preset || ""),
    })));
    preset.value = project?.tool_preset || "";
    data.groups.forEach((group) => {
      const current = stored.deny.includes(group) ? "deny" : stored.allow.includes(group) ? "allow" : "";
      const select = el("select", { "aria-label": group }, STATES.map(([value, label]) =>
        el("option", { value, text: t(label), selected: value === current })));
      selects.set(group, select);
      groups.append(el("label.toolbox-group", {}, [el("span", { text: group }), select]));
    });
    describe();
  }).catch(() => {
    catalog = null;
    groups.append(el("p.muted", { text: t("Tool groups not available: the engine did not answer.") }));
  });

  const value = () => {
    if (!catalog) return null;
    const toolbox = { allow: [], deny: [] };
    selects.forEach((select, group) => { if (select.value) toolbox[select.value].push(group); });
    return { tool_preset: preset.value, toolbox };
  };
  return { element, value, ready };
}

/** The chat's own tool groups (sidebar menu "Tools of this chat..."): saved with PATCH /api/conversations/<id>. */
export function openChatToolboxDialog(client, conversation) {
  const { body, footer, close } = openDialog({ title: t("Tools of this chat") });
  const fields = projectToolboxFields(client, conversation, { presets: false });
  body.append(fields.element);
  footer.append(el("button.button", { text: t("Cancel"), onclick: close }), el("button.button.primary", {
    text: t("Save"), onclick: async () => {
      const chosen = fields.value();
      if (!chosen) { close(); return; }
      try {
        await client.updateConversation(conversation.id, { toolbox: chosen.toolbox });
        close();
      } catch (error) { showToast(error.message, { error: true }); }
    },
  }));
}

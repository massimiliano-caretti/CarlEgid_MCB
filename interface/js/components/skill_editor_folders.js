/**
 * The skill folders of the Memory panel's skills tab (UNS-15, the owner's): the SKILL.md files of the open chat's
 * project and of the home (and the enabled plugins', read-only), the usable ones and those the discovery could not
 * use, with their error; Edit opens the skills editor on one. Loaded when the skills tab opens, the owner's only.
 * SKC-1: each with its verdict against the Agent Skills standard and Export (the standard .zip); New skill (the Skill
 * Creator) and Import a skill above the list (the same dialogs as the sidebar's Skills page).
 */

import { t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { downloadBlob, el, icon } from "../utils/dom.js";
import { ICONS } from "../utils/icons.js";
import { showToast } from "./toast.js";
import { skillEditorApi } from "./skill_editor_api.js";
import { SOURCE_LABELS, openSkillEditor } from "./skill_editor.js";
import { openSkillCreator, openSkillImport } from "./skill_editor_creator.js";
import { specBadge } from "./skill_editor_page.js";

/** Fills `box` with the skill folders (nothing when they are off or none exists). stillOn(): the tab is still shown. */
export async function renderSkillFolders(client, box, { conversationId = null, stillOn = () => true } = {}) {
  let found;
  try {
    [found] = await Promise.all([skillEditorApi.folders(client, conversationId), loadPageCatalog("skills")]);
  } catch (error) {
    if (error.status !== 403) showToast(error.message, { error: true });
    return;
  }
  if (!stillOn()) return;
  const refresh = () => renderSkillFolders(client, box, { conversationId, stillOn });
  if (!found.enabled) {
    box.replaceChildren();
    return;
  }
  const exportOne = async (skill) => {
    try {
      downloadBlob(await skillEditorApi.exportFolder(client, skill.path, conversationId), `${skill.name}.zip`);
    } catch (error) { showToast(error.message, { error: true }); }
  };
  box.replaceChildren(
    el("h4.memory-section", { text: t("Skill folders (SKILL.md)") }),
    el("p.muted", { text: t("Skills of the project and of your home folder, in the open format other tools share. An edit writes the file itself, after you confirm it; the version it replaces is kept.") }),
    el("div.skill-folders-actions", {}, [
      el("button.button.small", { text: t("New skill"), onclick: () => openSkillCreator(client, { conversationId, onCreated: refresh }) }),
      el("button.button.small", { text: t("Import a skill"), onclick: () => openSkillImport(client, { conversationId, onImported: refresh }) }),
    ]),
    ...found.skills.map((skill) => el("div.memory-item.skill-folder-row", {}, [
      el("div.memory-item-header", {}, [
        el("span.memory-type", { text: t(SOURCE_LABELS[skill.source] || skill.source) }),
        el("span.memory-item-name", { text: skill.name }),
        skill.error ? null : specBadge(skill),
        el("div.memory-item-actions", {}, [
          el("button.icon-button", { title: skill.editable ? t("Edit") : t("Show"), "aria-label": skill.editable ? t("Edit") : t("Show"),
            onclick: () => openSkillEditor(client, { kind: "file", path: skill.path, conversation_id: conversationId },
              { onSaved: refresh }) }, [icon(ICONS.edit)]),
          el("button.icon-button", { title: t("Export as a standard skill (.zip)"), "aria-label": t("Export as a standard skill (.zip)"),
            disabled: !skill.spec?.standard, onclick: () => exportOne(skill) }, [icon(ICONS.download)]),
        ]),
      ]),
      skill.description ? el("div.memory-item-description", { text: skill.description }) : null,
      skill.error ? el("div.skill-folder-error", { text: t("Not used: {error}", { error: skill.error }) }) : null,
      el("div.memory-item-meta", { text: skill.path }),
    ])),
  );
}

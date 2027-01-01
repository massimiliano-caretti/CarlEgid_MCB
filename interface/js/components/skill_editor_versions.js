/**
 * The kept versions of a skill (UNS-15): every state a save or a restore replaced, newest first, with its text and
 * Restore. A restore keeps the current state first (nothing is lost) and, for a file, asks the owner before writing
 * it in place (the engine asks again otherwise, 428; a file changed since it was opened is refused, 409).
 */

import { mark, t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { formatTime } from "../utils/dates.js";
import { confirmDialog, openDialog } from "./dialog.js";
import { showToast } from "./toast.js";
import { skillEditorApi } from "./skill_editor_api.js";

const REASON_LABELS = { edit: mark("Replaced by an edit"), restore: mark("Replaced by a restore") };

function versionText(version) {
  if (version.kind === "file") return version.text;
  return [version.name, version.description, version.trigger || null, "", version.body]
    .filter((part) => part !== null).join("\n");
}

/** onRestored(draft): the skill as the restore left it. */
export async function openSkillVersions(client, ref, draft, onRestored) {
  let versions;
  try { ({ versions } = await skillEditorApi.versions(client, ref)); } catch (error) {
    showToast(error.message, { error: true });
    return null;
  }
  const { body, footer, close } = openDialog({ title: t("Versions of {name}", { name: draft.name }), wide: true });
  if (!versions.length) body.append(el("p.muted", { text: t("No earlier version yet: each save keeps the one it replaces.") }));
  const restore = async (version) => {
    const confirm = draft.in_place && await confirmDialog(t("Put this version back?"),
      t("This writes {path}. The current text is kept as a version first.", { path: draft.path }), t("Restore"));
    if (draft.in_place && !confirm) return;
    try {
      const restored = await skillEditorApi.restore(client, ref, version.id, draft.base_hash, Boolean(confirm));
      showToast(t("Version restored: the one it replaced is kept"));
      close();
      onRestored?.(restored);
    } catch (error) {
      showToast(error.message, { error: true });
    }
  };
  for (const version of versions) {
    const text = el("pre.skill-editor-view", { text: versionText(version), hidden: true });
    body.append(el("div.skill-versions-item", {}, [
      el("div.skill-versions-head", {}, [
        el("strong", { text: formatTime(version.replaced_at) }),
        el("span.muted", { text: t(REASON_LABELS[version.reason] || version.reason) }),
        el("span", { text: version.name }),
        el("span.actions", {}, [
          el("button.button.small", { text: t("Show"), onclick: () => { text.hidden = !text.hidden; } }),
          el("button.button.small", { text: t("Restore"), disabled: !draft.editable, onclick: () => restore(version) }),
        ]),
      ]),
      text,
    ]));
  }
  footer.append(el("button.button", { text: t("Close"), onclick: close }));
  return { close };
}

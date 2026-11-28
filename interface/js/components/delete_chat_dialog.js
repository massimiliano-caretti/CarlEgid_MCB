/**
 * Deleting a chat (engine/api/chat_deletion.py): a chat with an isolated worktree or recordings is deleted only
 * after the user says what to do with each of them; nothing is preselected, so "Delete" stays disabled until every
 * attached part has an answer.
 *
 *   worktree    merge into the project (then the copy goes to the trash) / discard to the trash / keep
 *   recordings  delete them too / keep them
 *
 * A chat with neither gets the plain confirmation it always had. The pure helpers (what needs an answer, the query of
 * the request) are tested in node.
 */

import { mark, t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { openDialog } from "./dialog.js";

export const WORKTREE_OPTIONS = [
  { value: "merge", label: mark("Merge the changes into the project, then move the copy to the trash") },
  { value: "discard", label: mark("Discard the copy (it goes to CarlEgid's trash)") },
  { value: "keep", label: mark("Keep the copy and its branch") },
];
export const RECORDING_OPTIONS = [
  { value: "delete", label: mark("Delete the recordings too") },
  { value: "keep", label: mark("Keep the recordings") },
];
const MAX_SHOWN_CHANGES = 20;

/** The attached parts that need an answer: ["worktree", "recordings"] (empty = a plain deletion). */
export function partsToAsk(attached) {
  const parts = [];
  if (attached?.worktree) parts.push("worktree");
  if (attached?.recordings?.length) parts.push("recordings");
  return parts;
}

/** The query string of the deletion for the answers given ("" when there is none). */
export function deletionQuery(choices = {}) {
  const params = [];
  if (choices.worktree) params.push(`worktree=${encodeURIComponent(choices.worktree)}`);
  if (choices.recordings) params.push(`recordings=${encodeURIComponent(choices.recordings)}`);
  return params.length ? `?${params.join("&")}` : "";
}

/** Whether every attached part has an answer. */
export function answered(attached, choices) {
  return partsToAsk(attached).every((part) => Boolean(choices?.[part]));
}

/** The toasts after the deletion: where a kept worktree or kept recordings are. */
export function keptNotes(result) {
  const notes = [];
  if (result?.worktree?.choice === "keep") notes.push(t("The worktree was kept: {path}", { path: result.worktree.path }));
  if (result?.worktree?.branch_kept) notes.push(t("The branch {branch} was kept: it has commits not merged", { branch: result.worktree.branch_kept }));
  if (result?.recordings?.choice === "keep") notes.push(t("The recordings were kept: {folder}", { folder: result.recordings.folder }));
  return notes;
}

function choiceGroup(name, title, options, onChange) {
  return el("fieldset.delete-choice", {}, [
    el("legend", { text: title }),
    ...options.map((option) => el("label.delete-choice-option", {}, [
      el("input", { type: "radio", name, value: option.value, onchange: () => onChange(option.value) }),
      " ", t(option.label),
    ])),
  ]);
}

/**
 * Asks what to do with the worktree and the recordings of the chat. Resolves to { worktree?, recordings? }, or null
 * when the user cancels.
 */
export function askDeletionChoices(title, attached) {
  return new Promise((resolve) => {
    let done = false;
    const choices = {};
    const { close, body, footer } = openDialog({ title: t("Delete the chat?"), onClose: () => { if (!done) resolve(null); } });
    const confirm = el("button.button.danger", { text: t("Delete"),
      onclick: () => { if (!answered(attached, choices)) return; done = true; close(); resolve({ ...choices }); } });
    confirm.disabled = true;                              // until every attached part has an answer
    const changed = (part) => (value) => { choices[part] = value; confirm.disabled = !answered(attached, choices); };
    body.append(el("p", { text: t("\"{title}\" has work that is not kept anywhere else. Choose what to do with it before the chat is deleted.", { title }) }));
    if (attached.worktree) {
      const worktree = attached.worktree;
      const changes = worktree.changes || [];
      body.append(choiceGroup("delete-worktree",
        t("Isolated worktree of {folder} ({count} files changed)", { folder: worktree.source, count: worktree.change_count || 0 }),
        WORKTREE_OPTIONS, changed("worktree")));
      if (changes.length) {
        const shown = changes.slice(0, MAX_SHOWN_CHANGES).map((change) => `${change.status}  ${change.path}`);
        if ((worktree.change_count || 0) > shown.length) shown.push(t("and {count} more", { count: worktree.change_count - shown.length }));
        body.append(el("pre.delete-choice-files", { text: shown.join("\n") }));
      }
    }
    if (attached.recordings?.length) {
      body.append(choiceGroup("delete-recordings", t("Recordings of the chat ({count})", { count: attached.recordings.length }),
        RECORDING_OPTIONS, changed("recordings")));
    }
    footer.append(el("button.button", { text: t("Cancel"), onclick: () => close() }), confirm);
  });
}

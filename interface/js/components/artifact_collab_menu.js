// @ts-check
/**
 * The collaboration actions of an artifact's menus (the panel's "…", a card's "…", the shared view's header) and the
 * folders of the artifacts page (engine/assistant/artifacts/collab.py):
 *
 *   collabMenuItems(client, artifact, options)   Save a copy (anybody who can view it), Compare with the previous
 *                                                (when given), Move to a folder (the owner)
 *   saveCopy(client, artifact, shareToken)       "Copy of <title>", a new artifact of the user's, opened at once
 *   openFolderDialog(client, artifact, onDone)   a name (with the folders already used) or none
 *   folderBar(folders, current, onPick)          the chips above the entries: All · each folder · Not in a folder
 */

import { t } from "../i18n/index.js";
import { titleOf } from "./artifact_noun.js";
import { el } from "../utils/dom.js";
import { LUCIDE } from "../utils/lucide_icons.js";
import { openDialog } from "./dialog.js";
import { showToast } from "./toast.js";
import { announceChange, artifactsApi, isMine } from "./artifacts_api.js";

/** The value of the "Not in a folder" chip (the engine's folder="" filter). */
export const NO_FOLDER = "";

/**
 * Saves a copy and opens it.
 * @param {any} client
 * @param {any} artifact
 * @param {string} [shareToken] the share link's token when the artifact was opened by its link
 */
export async function saveCopy(client, artifact, shareToken = "") {
  try {
    const made = await artifactsApi.copy(client, artifact.id, t("Copy of {title}", { title: titleOf(artifact) }), shareToken);
    showToast(t("Copy saved in your Showcase"));
    announceChange({ id: made?.id });
    if (made?.id) import("./artifact_viewer.js").then((m) => m.openArtifactViewer(client, made.id, { fullscreen: true }));
    return made;
  } catch (error) {
    showToast(error.message, { error: true });
    return null;
  }
}

/**
 * @param {any} client
 * @param {any} artifact
 * @param {{shareToken?: string, onCompare?: (() => void)|null, onChanged?: () => void}} [options]
 */
export function collabMenuItems(client, artifact, { shareToken = "", onCompare = null, onChanged } = {}) {
  return [
    onCompare ? { label: t("Compare with the previous"), hint: t("What the last version changed"), icon: LUCIDE.history, run: onCompare } : null,
    { label: t("Save a copy"), hint: t("A copy of your own, in your Showcase"), icon: LUCIDE.gitFork, run: () => saveCopy(client, artifact, shareToken) },
    isMine(artifact) ? { label: artifact.folder ? t("Move to another folder") : t("Move to a folder"),
      hint: artifact.folder || "", icon: LUCIDE.folder, run: () => openFolderDialog(client, artifact, onChanged) } : null,
  ];
}

/**
 * @param {any} client
 * @param {any} artifact
 * @param {() => void} [onDone]
 */
export async function openFolderDialog(client, artifact, onDone) {
  const { close, body, footer } = openDialog(/** @type {any} */ ({ title: t("Move to a folder") }));
  let folders = [];
  try { folders = await artifactsApi.folders(client); } catch (_) { folders = []; }
  const listId = `artifact-folders-${Date.now()}`;
  const input = el("input.artifact-folder-input", { value: artifact.folder || "", list: listId, maxlength: "80",
    placeholder: t("Folder name"), "aria-label": t("Folder name") });
  const save = async (name) => {
    try { await artifactsApi.setFolder(client, artifact.id, name); } catch (error) { showToast(error.message, { error: true }); return; }
    artifact.folder = String(name || "").trim();
    showToast(artifact.folder ? t("Moved to {folder}", { folder: artifact.folder }) : t("Out of its folder"));
    close();
    announceChange({ id: artifact.id });
    onDone?.();
  };
  input.addEventListener("keydown", (event) => { if (event.key === "Enter") { event.preventDefault(); save(input.value); } });
  body.append(el("p.muted", { text: t("Folders keep related Applices together; the Showcase shows one folder at a time.") }),
    input, el("datalist", { id: listId }, folders.map((folder) => el("option", { value: folder.name }))));
  footer.append(el("button.button", { type: "button", text: t("Cancel"), onclick: () => close() }),
    artifact.folder ? el("button.button", { type: "button", text: t("No folder"), onclick: () => save("") }) : null,
    el("button.button.primary", { type: "button", text: t("Move"), onclick: () => save(input.value) }));
  setTimeout(() => input.focus());
}

/**
 * The folder chips (null when the user has no folder yet).
 * @param {{name: string, count: number}[]} folders
 * @param {string|null} current null = all
 * @param {(folder: string|null) => void} onPick
 */
export function folderBar(folders, current, onPick) {
  if (!folders.length) return null;
  const chip = (value, label, count = null) => el(`button.artifacts-folder-chip${current === value ? ".on" : ""}`, {
    type: "button", "aria-pressed": String(current === value), onclick: () => onPick(value),
  }, [el("span", { text: label }), count === null ? null : el("span.artifacts-folder-count", { text: String(count) })]);
  return el("nav.artifacts-folders", { "aria-label": t("Folders") }, [
    chip(null, t("All folders")),
    ...folders.map((folder) => chip(folder.name, folder.name, folder.count)),
    chip(NO_FOLDER, t("Not in a folder")),
  ]);
}

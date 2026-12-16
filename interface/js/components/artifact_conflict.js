// @ts-check
/**
 * A page's own Save (window.carlegid.publish, e.g. an office editor's Ctrl+S) with optimistic concurrency
 * (docs/ARTIFACTS.md §1 "Saves at the same time"; engine/assistant/artifacts/merge.py):
 *
 *   baseFor(artifact)                  the version a page of this artifact was loaded with: the viewer's record, or
 *                                      the newest version this browser's pages saved since (a frame opened again
 *                                      after its own save)
 *   publishFromPage(bridge, params)    POST .../runtime/publish with base_version: the engine merges a save based on
 *                                      an older version with the saves made since (the answer's merged_with: the
 *                                      frame is loaded again, so the page shows the merged text), or answers 409 when
 *                                      both changed the same lines: then chooseOnConflict asks the user
 *   chooseOnConflict(bridge, files)    "Keep mine" (saved again with force) / "Take theirs" (the frame reloads the
 *                                      current version, these changes are dropped) / "View both" (the current text
 *                                      against the page's, line by line) / Cancel (nothing saved, the page keeps its
 *                                      changes)
 *
 * A page that gives its own base_version keeps it; without any version (an old viewer) the save goes as before.
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";

/** @type {Map<string, number>} artifact id -> the newest version saved by a page in this browser */
const saved = new Map();
const MINE = "mine", THEIRS = "theirs";

/** @param {{id?: string, current_version?: number}} artifact @returns {number|null} */
export function baseFor(artifact) {
  const known = Number(artifact?.current_version);
  const mine = saved.get(String(artifact?.id || "")) || 0;
  const best = Math.max(Number.isInteger(known) ? known : 0, mine);
  return best > 0 ? best : null;
}

/**
 * @param {any} bridge an ArtifactBridge (call, artifactId, baseVersion, onNotice)
 * @param {Record<string, any>} params the page's {files, label, base_version?}
 * @param {(bridge: any, files: Record<string, any>) => Promise<string|null>} [choose]
 */
export async function publishFromPage(bridge, params, choose = chooseOnConflict) {
  const path = `/api/artifacts/${encodeURIComponent(bridge.artifactId)}/runtime/publish`;
  const base = Number.isInteger(params.base_version) ? params.base_version : bridge.baseVersion;
  const files = params.files && typeof params.files === "object" ? params.files : {};
  /** @type {Record<string, any>} */
  const body = { files, label: params.label === undefined || params.label === null ? "" : String(params.label) };
  if (Number.isInteger(base)) body.base_version = base;
  if (typeof params.title === "string" && params.title.trim()) body.title = params.title;   // a new name for it
  let answer;
  try {
    answer = await bridge.call(path, { method: "POST", body });
  } catch (error) {
    if (/** @type {any} */ (error)?.status !== 409 || !Number.isInteger(base)) throw error;
    const choice = await choose(bridge, files);
    if (choice === THEIRS) setTimeout(() => bridge.onNotice?.("reload", {}), 0);
    if (choice !== MINE) throw error;
    answer = await bridge.call(path, { method: "POST", body: { ...body, force: true } });
  }
  if (Number.isInteger(answer?.version)) {
    bridge.baseVersion = answer.version;
    saved.set(String(bridge.artifactId), Math.max(saved.get(String(bridge.artifactId)) || 0, answer.version));
  }
  if (answer?.merged_with) setTimeout(() => bridge.onNotice?.("reload", {}), 0);   // show the merged text
  return answer;
}

/**
 * The current text of the files the page sent ("" for a file the current version does not have).
 * @param {any} bridge @param {string[]} paths
 */
async function currentTexts(bridge, paths) {
  const a = encodeURIComponent(bridge.artifactId);
  return Promise.all(paths.map(async (path) => {
    try {
      const found = await bridge.call(`/api/artifacts/${a}/source?path=${encodeURIComponent(path)}`);
      return typeof found?.content === "string" ? found.content : "";
    } catch (_) { return ""; }
  }));
}

/**
 * The user's choice after a conflict: "mine", "theirs" or null (cancelled).
 * @param {any} bridge @param {Record<string, any>} files
 * @returns {Promise<string|null>}
 */
export async function chooseOnConflict(bridge, files) {
  const { openDialog } = await import("./dialog.js");
  return new Promise((resolve) => {
    let answered = false;
    const { close, body, footer, dialog } = openDialog(/** @type {any} */ ({ title: t("Someone else changed this AppliCE"),
      wide: true, onClose: () => { if (!answered) resolve(null); } }));
    dialog.classList.add("artifact-conflict-dialog");
    const answer = (/** @type {string} */ choice) => { answered = true; close(); resolve(choice); };
    const both = el("div.artifact-conflict-both", { hidden: true });
    body.append(el("p", { text: t("Your changes and the ones saved meanwhile touch the same lines. Choose which to keep.") }), both);
    const view = el("button.button", { text: t("View both"), onclick: async () => {
      const paths = Object.keys(files).filter((path) => typeof files[path] === "string");
      const theirs = await currentTexts(bridge, paths);
      const { renderChanges } = await import("./artifact_changes.js");
      both.replaceChildren(...paths.map((path, index) => renderChanges(theirs[index], files[path], path,
        { versions: t("Theirs → yours") })));
      both.hidden = false;
      view.disabled = true;
    } });
    footer.append(
      el("button.button", { text: t("Cancel"), onclick: () => close() }),
      view,
      el("button.button", { text: t("Take theirs"), onclick: () => answer(THEIRS) }),
      el("button.button.primary", { text: t("Keep mine"), onclick: () => answer(MINE) }),
    );
  });
}

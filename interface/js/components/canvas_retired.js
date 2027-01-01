// @ts-check
/**
 * The old canvas documents (docs/ARTIFACTS.md §9). The canvas document editor was removed: every canvas document was
 * copied into a document artifact at start-up (engine/assistant/artifacts/canvas_migration.py), so a canvas
 * document's preview (a tool result of a chat of before, the notes of a recording of before) opens that artifact in
 * the artifact panel. GET /api/artifacts/canvas/{id} names it (null: not copied, or not the caller's).
 *
 *   if (isCanvasDocument(preview)) openRetiredDocument(client, preview);
 */

import { t } from "../i18n/index.js";
import { openArtifact } from "./artifact_card.js";
import { artifactsApi } from "./artifacts_api.js";
import { showToast } from "./toast.js";

/**
 * True for an old canvas document's preview.
 * @param {any} preview
 */
export function isCanvasDocument(preview) {
  return preview?.preview_kind === "document" && Boolean(preview.document_id);
}

/**
 * Opens the document artifact a canvas document was copied into; a notice when there is none.
 * @param {{request: (path: string, options?: any) => Promise<any>}} client the engine client
 * @param {{document_id: string}} preview
 * @param {(client: any, id: string) => any} [open] opens an artifact in the panel (artifact_card.js openArtifact)
 * @param {(text: string) => any} [notify] tells the user the document is not there (a toast)
 * @returns {Promise<boolean>} true when the artifact opened
 */
export async function openRetiredDocument(client, preview, open = openArtifact, notify = (text) => showToast(text, { error: true })) {
  try {
    const copy = await artifactsApi.canvasCopy(client, preview.document_id);
    if (copy?.artifact_id) {
      await open(client, String(copy.artifact_id));
      return true;
    }
  } catch (_) { /* the notice below */ }
  notify(t("Document not found"));
  return false;
}

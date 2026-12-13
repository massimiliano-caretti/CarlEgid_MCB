// @ts-check
/**
 * The old canvas documents, unified into the document artifact (docs/ARTIFACTS.md §9). With interface.canvas_documents
 * off (the runtime config's canvas_documents false, the default) a canvas document's preview (a tool result of a chat
 * of before, a recording's notes) opens the document artifact it was copied into (GET /api/canvas/{id} answers its
 * artifact_id) in the artifact panel; a document the engine could not copy opens in the old editor as before.
 *
 *   if (canvasRetired(preview)) openRetiredDocument(client, preview, () => showTheOldEditor());
 */

import { appState } from "../state/app_state.js";
import { openArtifact } from "./artifact_card.js";

/**
 * True for a canvas document's preview while the old canvas is off (and not already sent back to the old editor).
 * @param {any} preview
 * @param {any} [config] the runtime config (the app state's by default)
 */
export function canvasRetired(preview, config = appState.get("config")) {
  return preview?.preview_kind === "document" && !preview.legacy && Boolean(preview.document_id)
    && config?.canvas_documents === false;
}

/**
 * Opens the document artifact a canvas document was copied into; `fallback` (the old editor) when there is none.
 * @param {{canvasDocument: (id: string) => Promise<any>}} client
 * @param {{document_id: string}} preview
 * @param {() => void} fallback
 * @param {(client: any, id: string) => any} [open] opens an artifact in the panel (artifact_card.js openArtifact)
 * @returns {Promise<boolean>} true when the artifact opened
 */
export async function openRetiredDocument(client, preview, fallback, open = openArtifact) {
  try {
    const document = await client.canvasDocument(preview.document_id);
    if (document?.artifact_id) {
      await open(client, String(document.artifact_id));
      return true;
    }
  } catch (_) { /* the old editor below says what is wrong */ }
  fallback();
  return false;
}

// @ts-check
/**
 * The `export` call of an artifact's page (carlegid.export / carlegid.exportFormats,
 * engine/assistant/artifacts/runtime/bridge.py), answered for artifact_bridge.js through the engine's export route,
 * the one the viewer's Download menu uses (GET /api/artifacts/{id}/export: the viewer's role, the kind's formats and
 * the export's own limits are checked there; a picture or a video carries the AI mark, export_mark.py).
 *
 *   format ""      {formats}: what the kind exports (the page offers only these)
 *   format "docx"  the export of the version the frame shows (its address's /v/<n>/, else the current one), saved by
 *                  THIS window (the frame's sandbox may start no download), answered {name, size, type}
 * A format the kind does not list, or an export that failed (a missing converter is named), is refused with the
 * engine's message; nothing is saved then.
 */

import { t } from "../i18n/index.js";
import { exportBlob } from "./artifacts_api.js";

export const MAX_FORMAT_CHARS = 10;

/** @param {any} value */
function text(value) {
  return value === undefined || value === null ? "" : String(value);
}

/** @param {number} status @param {string} message */
function refusal(status, message) {
  const error = /** @type {Error & {status?: number}} */ (new Error(message));
  error.status = status;
  return error;
}

/**
 * The version in the frame's address (/a/<id>/v/<n>/, /a/<id>/@<key>/v/<n>/), null for the current one.
 * @param {string} src
 */
export function frameVersion(src) {
  const found = /\/a\/[^/?#]+\/(?:@[^/?#]+\/)?v\/(\d+)\//.exec(text(src).split("#", 1)[0]);
  return found ? Number(found[1]) : null;
}

/**
 * @param {any} bridge the ArtifactBridge (call(), save(), artifactId, frame)
 * @param {Record<string, any>} params
 */
export async function exportCall(bridge, params) {
  const format = text(params.format).trim().toLowerCase().replace(/^\./, "").slice(0, MAX_FORMAT_CHARS);
  if (format && !/^[a-z0-9]+$/.test(format)) throw refusal(400, t("Unknown format: {format}", { format }));
  const version = frameVersion(bridge.frame?.src);
  const query = `format=${encodeURIComponent(format)}${version ? `&version=${version}` : ""}`;
  const answer = await bridge.call(`/api/artifacts/${encodeURIComponent(bridge.artifactId)}/export?${query}`);
  const formats = Array.isArray(answer?.formats) ? answer.formats.map(String) : [];
  if (!format) return { formats };
  if (!formats.includes(format)) throw refusal(400, t("Unknown format: {format}", { format }));
  if (!answer.ok) throw refusal(409, text(answer.message) || t("Export failed"));
  const blob = exportBlob(answer);
  const name = text(answer.filename) || `artifact.${format}`;
  bridge.save(blob, name);
  return { name, size: blob.size, type: blob.type };
}

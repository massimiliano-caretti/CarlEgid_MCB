// @ts-check
/**
 * The `form` calls of an artifact's page (carlegid.form, engine/assistant/artifacts/runtime/bridge.py), answered for
 * artifact_bridge.js through the engine's routes (engine/api/routes/files/artifact_responses.py), which check the kind,
 * the form's mode and the viewer's role again (listing and deleting: the owner and the editors only).
 *
 *   form.submit      the respondent's answers (JSON) and files ({field id: File}) in one multipart POST
 *   form.responses   one page of responses (after, limit)
 *   form.delete      one response and its files
 */

/** @param {any} value */
function text(value) {
  return value === undefined || value === null ? "" : String(value);
}

/**
 * @param {any} bridge the ArtifactBridge (call(), artifactId)
 * @param {string} method
 * @param {Record<string, any>} params
 */
export async function formCall(bridge, method, params) {
  const base = `/api/artifacts/${encodeURIComponent(bridge.artifactId)}/runtime/form/responses`;
  if (method === "form.submit") {
    const answers = params.answers, files = params.files, body = new FormData();
    body.append("answers", JSON.stringify(answers && typeof answers === "object" && !Array.isArray(answers) ? answers : {}));
    for (const [name, file] of Object.entries(files && typeof files === "object" ? files : {})) {
      if (file instanceof Blob) body.append(`file.${name}`, file, file instanceof File && file.name ? file.name : "file");
    }
    return bridge.call(base, { method: "POST", body });
  }
  if (method === "form.responses") {
    const query = new URLSearchParams();
    if (params.after) query.set("after", text(params.after));
    if (params.limit) query.set("limit", text(params.limit));
    return bridge.call(`${base}?${query}`);
  }
  return (await bridge.call(`${base}/${encodeURIComponent(text(params.id))}`, { method: "DELETE" })).deleted;
}

/**
 * The skills editor's calls (engine/api/routes/knowledge/skill_editor.py, UNS-15), through client.request
 * (engine_client.js is at its size limit: no new methods there). A skill is a ref: {kind: "learned", id} or
 * {kind: "file", path, conversation_id} (a SKILL.md the discovery found; the chat's open project is looked in too).
 *
 *   folders   GET  /api/skill-editor/folders?conversation_id=   the SKILL.md files (owner only)
 *   open      GET  /api/skill-editor/skill?ref                  the draft as stored (with its base_hash)
 *   check     POST /api/skill-editor/check {ref, fields}        errors, warnings, the model's view
 *   save      PUT  /api/skill-editor/skill {ref, fields, base_hash, confirm}   428: confirm first; 409: stale
 *   versions  GET  /api/skill-editor/versions?ref               the kept versions, newest first
 *   restore   POST /api/skill-editor/restore {ref, version_id, base_hash, confirm}
 *   test      POST /api/skill-editor/test {ref, query}          would this request select the skill today
 *
 * The Skill Creator and portability (SKC-1, engine/api/routes/knowledge/skill_creator.py), the owner's only:
 *   locations GET  /api/skill-editor/locations?conversation_id=   where a new skill can go, the body's template
 *   draft     POST /api/skill-editor/draft {location, name, description, body, files}   strict check, model's view
 *   create    POST /api/skill-editor/create {...the same}       writes the new folder (409: the name is taken)
 *   import    POST /api/skill-editor/import {path, location, name, dry_run}   a local folder or .skill / .zip
 *   exportFolder GET /api/skill-editor/export?path=&format=     the standard archive (a Blob)
 * The official catalogs (engine/api/routes/integrations/skill_catalog.py), the owner's only:
 *   catalog   GET  /api/skill-catalog?refresh=                  the configured repositories' skills (fetched on demand)
 *   install   POST /api/skill-catalog/install {source, path, location, name, confirm_bytes}
 */

/** The ref's own fields only (never the draft's text in a query string). */
export function refOf(ref) {
  const found = { kind: ref.kind || "learned" };
  if (ref.id) found.id = ref.id;
  if (ref.path) found.path = ref.path;
  if (ref.conversation_id) found.conversation_id = ref.conversation_id;
  return found;
}

const query = (ref) => new URLSearchParams(refOf(ref)).toString();

export const skillEditorApi = {
  folders: (client, conversationId) =>
    client.request(`/api/skill-editor/folders${conversationId ? `?conversation_id=${encodeURIComponent(conversationId)}` : ""}`),
  open: (client, ref) => client.request(`/api/skill-editor/skill?${query(ref)}`),
  check: (client, ref, fields) => client.request("/api/skill-editor/check", { method: "POST", body: { ...refOf(ref), ...fields } }),
  save: (client, ref, fields, baseHash, confirm = false) => client.request("/api/skill-editor/skill", {
    method: "PUT", body: { ...refOf(ref), ...fields, base_hash: baseHash, confirm } }),
  versions: (client, ref) => client.request(`/api/skill-editor/versions?${query(ref)}`),
  restore: (client, ref, versionId, baseHash, confirm = false) => client.request("/api/skill-editor/restore", {
    method: "POST", body: { ...refOf(ref), version_id: versionId, base_hash: baseHash, confirm } }),
  test: (client, ref, text) => client.request("/api/skill-editor/test", { method: "POST", body: { ...refOf(ref), query: text } }),
  locations: (client, conversationId) =>
    client.request(`/api/skill-editor/locations${conversationId ? `?conversation_id=${encodeURIComponent(conversationId)}` : ""}`),
  draft: (client, fields) => client.request("/api/skill-editor/draft", { method: "POST", body: fields }),
  create: (client, fields) => client.request("/api/skill-editor/create", { method: "POST", body: fields }),
  importSkill: (client, fields, dryRun = true) => client.request("/api/skill-editor/import", {
    method: "POST", body: { ...fields, dry_run: dryRun } }),
  exportFolder: async (client, path, conversationId, format = "zip") => {
    const params = new URLSearchParams({ path, format });
    if (conversationId) params.set("conversation_id", conversationId);
    return (await client.request(`/api/skill-editor/export?${params}`)).blob();
  },
  catalog: (client, refresh = false) => client.request(`/api/skill-catalog${refresh ? "?refresh=true" : ""}`),
  install: (client, fields) => client.request("/api/skill-catalog/install", { method: "POST", body: fields }),
};

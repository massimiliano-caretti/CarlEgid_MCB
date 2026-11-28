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
};

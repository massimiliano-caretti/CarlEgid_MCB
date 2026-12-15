/**
 * The Skill Creator's evaluation calls (engine/api/routes/knowledge/skill_evals.py, SKC-2), through client.request
 * (engine_client.js is at its size limit: no new methods there). A skill is a ref {path, conversation_id}: the path of
 * its SKILL.md as the discovery found it (the chat's open project is looked in too). Owner only.
 *
 *   overview   GET  /api/skill-evals/overview?ref                the skill, cases, iterations, queries, job, models
 *   saveCase   PUT  /api/skill-evals/case {ref, case}            writes evals/<case>/
 *   removeCase POST /api/skill-evals/case/remove {ref, name, confirm}
 *   runs       POST /api/skill-evals/runs {ref, cases, repetitions, model, baseline}   the runs' job
 *   job        GET  /api/skill-evals/job;   cancel  POST /api/skill-evals/job/cancel
 *   iteration  GET  /api/skill-evals/iteration?ref&number       one iteration for the review
 *   fileUrl    GET  /api/skill-evals/file?ref&iteration&case&config&run&name   one output file (a download type)
 *   feedback   PUT  /api/skill-evals/feedback {ref, iteration, case, text}
 *   improve    POST /api/skill-evals/improve {ref, iteration, model}             the draft's job
 *   apply      POST /api/skill-evals/improve/apply {ref, description, body, base_hash, confirm}
 *   compare    POST /api/skill-evals/compare {ref, case, a, b, model}           the blind judge's job
 *   generate   POST /api/skill-evals/queries/generate {ref, model, count}       the trigger queries' job
 *   saveQueries PUT /api/skill-evals/queries {ref, queries}
 *   measure    POST /api/skill-evals/triggers/measure {ref, description, criterion}   embeddings only
 *   optimize   POST /api/skill-evals/triggers/optimize {ref, model, rounds, criterion}   the description loop's job
 *   applyDescription POST /api/skill-evals/triggers/apply {ref, description, base_hash, confirm}
 *   packageUrl GET  /api/skill-evals/package?ref                 the .skill archive
 */

/** The ref's own fields only. */
export function refOf(ref) {
  const found = { path: typeof ref === "string" ? ref : ref.path };
  if (typeof ref === "object" && ref.conversation_id) found.conversation_id = ref.conversation_id;
  return found;
}

const query = (params) => new URLSearchParams(Object.entries(params)
  .filter(([, value]) => value !== undefined && value !== null && value !== "")
  .map(([key, value]) => [key, String(value)])).toString();

const send = (client, path, method, ref, body = {}) => client.request(path, { method, body: { ...refOf(ref), ...body } });

export const skillEvalsApi = {
  overview: (client, ref) => client.request(`/api/skill-evals/overview?${query(refOf(ref))}`),
  saveCase: (client, ref, value) => send(client, "/api/skill-evals/case", "PUT", ref, { case: value }),
  removeCase: (client, ref, name, confirm = false) => send(client, "/api/skill-evals/case/remove", "POST", ref, { name, confirm }),
  runs: (client, ref, options) => send(client, "/api/skill-evals/runs", "POST", ref, options),
  job: (client) => client.request("/api/skill-evals/job"),
  cancel: (client) => client.request("/api/skill-evals/job/cancel", { method: "POST" }),
  iteration: (client, ref, number) => client.request(`/api/skill-evals/iteration?${query({ ...refOf(ref), number })}`),
  fileUrl: (client, ref, params) => client.withToken(client.url(`/api/skill-evals/file?${query({ ...refOf(ref), ...params })}`)),
  feedback: (client, ref, iteration, name, text) => send(client, "/api/skill-evals/feedback", "PUT", ref, { iteration, case: name, text }),
  improve: (client, ref, iteration, model) => send(client, "/api/skill-evals/improve", "POST", ref, { iteration, model }),
  apply: (client, ref, fields, baseHash, confirm = false) => send(client, "/api/skill-evals/improve/apply", "POST", ref, {
    ...fields, base_hash: baseHash, confirm }),
  compare: (client, ref, name, a, b, model) => send(client, "/api/skill-evals/compare", "POST", ref, { case: name, a, b, model }),
  generate: (client, ref, model, count = 20) => send(client, "/api/skill-evals/queries/generate", "POST", ref, { model, count }),
  saveQueries: (client, ref, queries) => send(client, "/api/skill-evals/queries", "PUT", ref, { queries }),
  measure: (client, ref, description, criterion) => send(client, "/api/skill-evals/triggers/measure", "POST", ref, { description, criterion }),
  optimize: (client, ref, model, rounds, criterion) => send(client, "/api/skill-evals/triggers/optimize", "POST", ref, { model, rounds, criterion }),
  applyDescription: (client, ref, description, baseHash, confirm = false) => send(client, "/api/skill-evals/triggers/apply", "POST", ref, {
    description, base_hash: baseHash, confirm }),
  packageUrl: (client, ref) => client.withToken(client.url(`/api/skill-evals/package?${query(refOf(ref))}`)),
};

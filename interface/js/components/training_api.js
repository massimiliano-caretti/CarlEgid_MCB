// @ts-check
/**
 * The Training page's calls (engine/api/routes/system/training.py, owner only), through client.request
 * (engine_client.js is at its size limit: no new methods there). Every action is the chat's own tool operation:
 * finetune_read plan / status, finetune_run start / resume / stop / export.
 *
 *   catalog      GET    /api/training/catalog            models, datasets (rows), configurations, the fields
 *   state        GET    /api/training/state              runs newest first, the active run, the queue
 *   plan         POST   /api/training/plan {args}
 *   start        POST   /api/training/start {args, confirm: true}       {started} now, or {queued}
 *   status       GET    /api/training/runs/{handle}
 *   stop         POST   /api/training/runs/{handle}/stop
 *   resume       POST   /api/training/runs/{handle}/resume {confirm: true}
 *   checkpoints  GET    /api/training/runs/{handle}/checkpoints       export sources, GGUF types, imatrix (UNS-7)
 *   exportRun    POST   /api/training/runs/{handle}/export {route, ollama_base, name, quantize, checkpoint, imatrix,
 *                                                         calibration, run, confirm}
 *   runConfig    GET    /api/training/runs/{handle}/config
 *   unqueue      DELETE /api/training/queue/{id}
 *   parseConfig  POST   /api/training/config/parse {text}
 *   dumpConfig   POST   /api/training/config/dump {args}
 *   saveConfig   POST   /api/training/config/save {name, args, overwrite}   409 when it exists
 *   loadConfig   GET    /api/training/config/{name}
 */

const part = (value) => encodeURIComponent(String(value));

export const trainingApi = {
  catalog: (client) => client.request("/api/training/catalog"),
  state: (client) => client.request("/api/training/state"),
  plan: (client, args) => client.request("/api/training/plan", { method: "POST", body: { args } }),
  start: (client, args) => client.request("/api/training/start", { method: "POST", body: { args, confirm: true } }),
  status: (client, handle) => client.request(`/api/training/runs/${part(handle)}`),
  stop: (client, handle) => client.request(`/api/training/runs/${part(handle)}/stop`, { method: "POST" }),
  resume: (client, handle) => client.request(`/api/training/runs/${part(handle)}/resume`, { method: "POST", body: { confirm: true } }),
  checkpoints: (client, handle) => client.request(`/api/training/runs/${part(handle)}/checkpoints`),
  exportRun: (client, handle, body) => client.request(`/api/training/runs/${part(handle)}/export`, { method: "POST", body }),
  runConfig: (client, handle) => client.request(`/api/training/runs/${part(handle)}/config`),
  unqueue: (client, id) => client.request(`/api/training/queue/${part(id)}`, { method: "DELETE" }),
  parseConfig: (client, text) => client.request("/api/training/config/parse", { method: "POST", body: { text } }),
  dumpConfig: (client, args) => client.request("/api/training/config/dump", { method: "POST", body: { args } }),
  saveConfig: (client, name, args, overwrite = false) =>
    client.request("/api/training/config/save", { method: "POST", body: { name, args, overwrite } }),
  loadConfig: (client, name) => client.request(`/api/training/config/${part(name)}`),
};

/** True while the page has something to follow: a run on the GPU or a queued one waiting. */
export function needsPolling(state) {
  return Boolean(state?.active) || (state?.queue || []).some((entry) => entry.state === "waiting" || entry.state === "held");
}

/** "12 min", "1 h 05 min" from seconds (null: ""). */
export function duration(seconds) {
  if (typeof seconds !== "number" || !isFinite(seconds) || seconds <= 0) return "";
  const minutes = Math.round(seconds / 60);
  return minutes < 60 ? `${minutes} min` : `${Math.floor(minutes / 60)} h ${String(minutes % 60).padStart(2, "0")} min`;
}

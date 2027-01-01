// @ts-check
/**
 * The Model Hub page's calls (engine/api/routes/system/model_hub.py, owner only) and its small formatters. Only the
 * calls marked NETWORK reach huggingface.co, each one because the owner pressed a button.
 *
 *   overview   GET  /api/model-hub/overview                      this computer, folders, WEB state
 *   search     POST /api/model-hub/search {query, kind, sort, gguf_only, author, cursor}     NETWORK
 *   repo       POST /api/model-hub/repo {repo, kind}             facts, files, quantisations     NETWORK
 *   header     POST /api/model-hub/header {repo, file}           a GGUF header (a few MB)       NETWORK
 *   readme     POST /api/model-hub/readme {repo, kind}           the model card                  NETWORK
 *   prepare    POST /api/model-hub/downloads/prepare {repo, kind, file}   the consent of one file
 *   start      POST /api/model-hub/downloads/start {token, confirm, allow_pickle}
 *   jobs / stop / followJobs (the downloads' Server-Sent Events)
 *   finetuned, local, scan {path}, approvals, approve {repo, revision, path, confirm}, revoke {repo, revision}
 */

const post = (client, path, body) => client.request(path, { method: "POST", body });

export const hubApi = {
  overview: (client) => client.request("/api/model-hub/overview"),
  search: (client, body) => post(client, "/api/model-hub/search", body),
  repo: (client, repo, kind = "model") => post(client, "/api/model-hub/repo", { repo, kind }),
  header: (client, repo, file) => post(client, "/api/model-hub/header", { repo, file }),
  readme: (client, repo, kind = "model") => post(client, "/api/model-hub/readme", { repo, kind }),
  prepare: (client, repo, kind, file) => post(client, "/api/model-hub/downloads/prepare", { repo, kind, file }),
  start: (client, token, allowPickle = false) => post(client, "/api/model-hub/downloads/start", { token, confirm: true, allow_pickle: allowPickle }),
  jobs: (client) => client.request("/api/model-hub/downloads"),
  stop: (client, id) => post(client, `/api/model-hub/downloads/${encodeURIComponent(id)}/stop`, {}),
  finetuned: (client) => client.request("/api/model-hub/finetuned"),
  local: (client) => client.request("/api/model-hub/local"),
  trashPreview: (client, name) => client.request(`/api/model-hub/local/${encodeURIComponent(name)}/trash`),
  trash: (client, name, size) => post(client, `/api/model-hub/local/${encodeURIComponent(name)}/trash`, { bytes: size }),
  scan: (client, path) => post(client, "/api/model-hub/scan", { path }),
  approvals: (client) => client.request("/api/model-hub/remote-code"),
  approve: (client, repo, revision, path = "") => post(client, "/api/model-hub/remote-code/approve", { repo, revision, path, confirm: true }),
  revoke: (client, repo, revision) => post(client, "/api/model-hub/remote-code/revoke", { repo, revision }),
};

/** Reads the downloads' stream until it ends or `signal` aborts; onJobs for every snapshot. */
export async function followJobs(client, onJobs, signal) {
  const response = await fetch(client.url("/api/model-hub/downloads/stream"), { headers: client.authHeaders(), signal, cache: "no-store" });
  if (!response.ok || !response.body) throw new Error(response.statusText || String(response.status));
  await globalThis.CarlEgidSse.readStream(response.body, (message) => {
    if (message.data) onJobs(JSON.parse(message.data));
  });
}

/** "5.2 GB", "820 MB", "12 KB" from bytes ("–" when unknown). */
export function bytes(value) {
  if (typeof value !== "number" || !isFinite(value) || value <= 0) return "–";
  /** @type {Array<[string, number]>} */
  const units = [["GB", 1e9], ["MB", 1e6], ["KB", 1e3]];
  for (const [unit, size] of units) if (value >= size) return `${(value / size).toFixed(value >= 10 * size ? 0 : 1)} ${unit}`;
  return `${value} B`;
}

/** "6.1 GB" from MB (the planner's unit). */
export function megabytes(value) {
  return typeof value === "number" && isFinite(value) ? bytes(value * 1048576) : "–";
}

/** 12 400 -> "12.4k", 3 100 000 -> "3.1M". */
export function compact(value) {
  if (typeof value !== "number" || !isFinite(value)) return "–";
  if (value >= 1e6) return `${(value / 1e6).toFixed(1)}M`;
  if (value >= 1e3) return `${(value / 1e3).toFixed(1)}k`;
  return String(Math.round(value));
}

/** "32k" tokens. */
export function tokens(value) {
  if (typeof value !== "number" || !value) return "–";
  return value >= 1024 ? `${Math.round(value / 1024)}k` : String(value);
}

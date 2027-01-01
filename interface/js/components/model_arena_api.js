// @ts-check
/**
 * The Model Arena page's calls (engine/api/routes/system/model_arena.py, owner only), through client.request and the
 * client's own Server-Sent Events reader (engine_client.js is at its size limit: no new methods there).
 *
 *   catalog   GET   /api/model-arena/catalog              the local chat models, defaults and limits, the wins
 *   run       POST  /api/model-arena/run {prompt, model_a, model_b, system, temperature, max_tokens, think, blind}
 *                                                         the events of docs/MODEL_ARENA.md (start, phase, delta,
 *                                                         result, error, yielded, done); aborting the signal stops it
 *   vote      POST  /api/model-arena/runs/{run_id}/vote {choice: a | b | tie}
 *   wins      GET   /api/model-arena/wins
 *   ratings   GET   /api/model-arena/ratings[?blind_only=true|false]   the leaderboard (left out: blind when enough)
 */

const part = (value) => encodeURIComponent(String(value));

export const arenaApi = {
  catalog: (client) => client.request("/api/model-arena/catalog"),
  wins: (client) => client.request("/api/model-arena/wins"),
  /** @param {any} client @param {boolean | null} [blindOnly] null: the engine chooses (blind when enough) */
  ratings: (client, blindOnly = null) => client.request(`/api/model-arena/ratings${blindOnly === null ? "" : `?blind_only=${blindOnly}`}`),
  vote: (client, runId, choice) => client.request(`/api/model-arena/runs/${part(runId)}/vote`, { method: "POST", body: { choice } }),
  /** @param {any} client @param {object} body @param {(event: any) => void} onEvent @param {AbortSignal} [signal] */
  async run(client, body, onEvent, signal) {
    const response = await fetch(client.url("/api/model-arena/run"), {
      method: "POST", headers: { "Content-Type": "application/json", ...client.authHeaders() }, body: JSON.stringify(body), signal,
    });
    await client.readEventStream(response, onEvent);
  },
};

/** "1.2 s", "340 ms" (null: "–"). */
export function millis(value) {
  if (typeof value !== "number" || !isFinite(value)) return "–";
  return value >= 1000 ? `${(value / 1000).toFixed(1)} s` : `${Math.round(value)} ms`;
}

/** "5.2 GB", "820 MB" from MB (null: "–"). */
export function megabytes(value) {
  if (typeof value !== "number" || !isFinite(value) || value <= 0) return "–";
  return value >= 1024 ? `${(value / 1024).toFixed(1)} GB` : `${Math.round(value)} MB`;
}

/** A plain number or "–". */
export function count(value) {
  return typeof value === "number" && isFinite(value) ? String(value) : "–";
}

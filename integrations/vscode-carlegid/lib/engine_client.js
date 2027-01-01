/**
 * HTTP client of the CarlEgid engine (only the configured engine address: no other network access).
 *
 * Authentication: the signed-in user's session token (lib/session.js, kept in VS Code's SecretStorage) goes with
 * every request as "Authorization: Bearer", and this computer's local owner key (lib/local_proof.js, SEC-16b) as
 * "X-CarlEgid-Local-Proof" when localProof gives one; a 401 calls onUnauthorized (the token is cleared, sign-in asked again);
 * a request that cannot reach the engine calls onUnreachable (the address is detected again: lib/engine_detect.js).
 * Feature detection: GET /api/editor/capabilities lists what the engine offers; an older engine answers 404 and
 * the extension falls back to the endpoints every engine has (chat, conversations, checkpoints).
 *
 * Pure module: fetch is injected (tested with `node --test` and a fake fetch).
 */

"use strict";

const { readEventStream } = require("./sse");
const { HEADER: LOCAL_PROOF_HEADER } = require("./local_proof");

class EngineError extends Error {
  constructor(message, status = 0) {
    super(message);
    this.status = status;
  }
}

class EngineClient {
  /**
   * @param {{ baseUrl: () => string, fetchImpl?: Function, token?: () => string|null, localProof?: () => string|null,
   *           onUnauthorized?: Function, onUnreachable?: Function, prepare?: () => Promise<any> }} options
   */
  constructor({ baseUrl, fetchImpl, token, localProof, onUnauthorized, onUnreachable, prepare }) {
    this.baseUrl = baseUrl;
    this.prepare = prepare || (async () => {});   // before every request: the address detected, the token loaded
    this.fetchImpl = fetchImpl || ((...args) => globalThis.fetch(...args));
    this.token = token || (() => null);
    this.localProof = localProof || (() => null);   // the local owner key, to a loopback engine only (app.js)
    this.onUnauthorized = onUnauthorized || (() => {});
    this.onUnreachable = onUnreachable || (() => {});
    this.capabilitiesPromise = null;
  }

  /** The Authorization header of the signed-in user ({} when signed out or for a sign-in call) and the local proof. */
  auth(anonymous = false) {
    const token = anonymous ? null : this.token();
    const proof = this.localProof();
    return { ...(token ? { Authorization: `Bearer ${token}` } : {}), ...(proof ? { [LOCAL_PROOF_HEADER]: proof } : {}) };
  }

  async failed(response) {
    let detail = response.statusText || `HTTP ${response.status}`;
    try {
      const data = await response.json();
      if (data && data.detail) detail = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
    } catch (_) { /* body that is not JSON */ }
    if (response.status === 401) {
      try { await this.onUnauthorized(detail); } catch (_) { /* the error below still reaches the caller */ }
    }
    return new EngineError(detail, response.status);
  }

  unreachable(error) {
    try { this.onUnreachable(); } catch (_) { /* detection is a help */ }
    return new EngineError(`CarlEgid engine not reachable (${error && error.message ? error.message : error})`, 0);
  }

  url(path) {
    return `${String(this.baseUrl() || "").replace(/\/+$/, "")}${path}`;
  }

  async raw(path, { method = "GET", body, signal, headers, anonymous = false } = {}) {
    let response;
    try {
      await this.prepare();
      response = await this.fetchImpl(this.url(path), {
        method,
        signal,
        headers: { "Content-Type": "application/json", ...this.auth(anonymous), ...(headers || {}) },
        body: body === undefined ? undefined : JSON.stringify(body),
      });
    } catch (error) {
      if (error && error.name === "AbortError") throw error;
      throw this.unreachable(error);
    }
    if (!response.ok) throw await this.failed(response);
    return response;
  }

  async request(path, options = {}) {
    const response = await this.raw(path, options);
    if (response.status === 204) return null;
    const text = await response.text();
    return text ? JSON.parse(text) : null;
  }

  /** {api, features: [...]}; an engine without the endpoint (404/405) gives {api: 1, features: []}. */
  capabilities() {
    if (!this.capabilitiesPromise) {
      this.capabilitiesPromise = this.request("/api/editor/capabilities")
        .then((data) => ({ api: Number(data && data.api) || 1, features: Array.isArray(data && data.features) ? data.features : [] }))
        .catch((error) => {
          if (error.status === 404 || error.status === 405) return { api: 1, features: [] };
          this.capabilitiesPromise = null;              // engine down: ask again next time
          throw error;
        });
    }
    return this.capabilitiesPromise;
  }

  resetCapabilities() {
    this.capabilitiesPromise = null;
  }

  async has(feature) {
    try {
      return (await this.capabilities()).features.includes(feature);
    } catch (_) {
      return false;
    }
  }

  /** POST of a file as multipart form data (the transcription of a recording): the JSON answer. */
  async upload(path, field, bytes, filename, extra = {}) {
    const form = new FormData();
    form.append(field, new Blob([bytes]), filename);
    for (const [key, value] of Object.entries(extra)) if (value !== undefined && value !== null) form.append(key, String(value));
    let response;
    try {
      await this.prepare();
      const auth = this.auth();                       // no Content-Type: fetch sets the multipart boundary
      response = await this.fetchImpl(this.url(path), { method: "POST", body: form, ...(Object.keys(auth).length ? { headers: auth } : {}) });
    } catch (error) {
      throw this.unreachable(error);
    }
    if (!response.ok) throw await this.failed(response);
    return response.json();
  }

  /** POST /api/chat and the events of the answer, one by one (awaited). */
  async streamChat(body, onEvent, signal) {
    const response = await this.raw("/api/chat", { method: "POST", body, signal });
    await readEventStream(response.body, onEvent);
  }
}

module.exports = { EngineClient, EngineError };

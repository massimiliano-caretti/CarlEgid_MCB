/**
 * fetch() over node:https / node:http that trusts CarlEgid's local certificate authority (engine/core/platform/tls.py).
 *
 * The engine serves HTTPS with a certificate signed by an authority made on the owner's computer, which VS Code's
 * built-in fetch does not know. This fetch:
 *   - pins the authority on first use, trust-on-first-use, ONLY over a loopback address (127.0.0.1 / ::1 /
 *     localhost): its public certificate is read once from GET /api/tls/authority.crt without verification (the
 *     connection never leaves this computer), stored by the caller (VS Code globalState) and from then on every
 *     connection is VERIFIED with it;
 *   - for any other host verifies normally against the system's authorities plus the pinned one (never unverified);
 *   - a pinned authority that no longer verifies a loopback engine (CarlEgid made a new one) is pinned again, once;
 *   - `caFile` (the carlegid.caFile setting) replaces the pin: no trust-on-first-use at all.
 * The trust store (the system's authorities plus the pinned one) is built ONCE per authority, with a keep-alive agent
 * of its own (PC-2.4): before, every new connection (a send after a pause: the engine closes idle connections after
 * 5 s) parsed all the system's authorities again first. The caFile is read again only when it changes on disk.
 *
 * It returns a web Response (status, ok, json(), text(), body as a ReadableStream): lib/sse.js reads it unchanged.
 * Pure Node module: no VS Code dependency (tested with `node --test`).
 */

"use strict";

const http = require("node:http");
const https = require("node:https");
const tls = require("node:tls");
const fs = require("node:fs");
const { Readable } = require("node:stream");

const AUTHORITY_PATH = "/api/tls/authority.crt";
const IDLE_MS = 4000;                                    // an idle kept-alive connection closes (uvicorn: 5 s)
const MAX_AGENTS = 4;                                    // trust stores kept (an authority made anew adds one)
const LOOPBACK = new Set(["127.0.0.1", "::1", "[::1]", "localhost"]);

function isLoopback(url) {
  try {
    return LOOPBACK.has(new URL(url).hostname);
  } catch (_) {
    return false;
  }
}

/** Method, headers and body bytes of a fetch() call (FormData, string, bytes), via a web Request. */
async function encode(url, init) {
  const request = new Request(url, { method: init.method || "GET", headers: init.headers, body: init.body });
  const headers = {};
  request.headers.forEach((value, key) => { headers[key] = value; });
  const bytes = init.body === undefined || init.body === null ? null : Buffer.from(await request.arrayBuffer());
  if (bytes) headers["content-length"] = String(bytes.length);
  return { method: request.method, headers, bytes };
}

function send(url, { method, headers, bytes }, tlsOptions, signal) {
  return new Promise((resolve, reject) => {
    const target = new URL(url);
    const library = target.protocol === "https:" ? https : http;
    const request = library.request(target, { method, headers, ...(target.protocol === "https:" ? tlsOptions : {}) },
      (response) => resolve(response));
    request.on("error", reject);
    if (signal) {
      if (signal.aborted) {
        request.destroy();
        const error = new Error("The operation was aborted");
        error.name = "AbortError";
        reject(error);
        return;
      }
      signal.addEventListener("abort", () => {
        const error = new Error("The operation was aborted");
        error.name = "AbortError";
        request.destroy(error);
      }, { once: true });
    }
    if (bytes) request.write(bytes);
    request.end();
  });
}

function toResponse(incoming) {
  const headers = new Headers();
  for (const [key, value] of Object.entries(incoming.headers)) {
    if (Array.isArray(value)) value.forEach((item) => headers.append(key, item));
    else if (value !== undefined) headers.set(key, String(value));
  }
  const empty = incoming.statusCode === 204 || incoming.statusCode === 304;
  if (empty) incoming.resume();
  return new Response(empty ? null : Readable.toWeb(incoming), {
    status: incoming.statusCode, statusText: incoming.statusMessage || "", headers });
}

async function readAll(incoming) {
  const chunks = [];
  for await (const chunk of incoming) chunks.push(chunk);
  return Buffer.concat(chunks).toString("utf8");
}

const TLS_ERRORS = new Set(["SELF_SIGNED_CERT_IN_CHAIN", "DEPTH_ZERO_SELF_SIGNED_CERT", "UNABLE_TO_VERIFY_LEAF_SIGNATURE",
  "UNABLE_TO_GET_ISSUER_CERT_LOCALLY", "CERT_SIGNATURE_FAILURE", "ERR_TLS_CERT_ALTNAME_INVALID", "CERT_UNTRUSTED"]);

/**
 * @param {{ getPinned?: () => string|null, setPinned?: (pem: string) => any, caFile?: () => string }} options
 * @returns {(url: string, init?: object) => Promise<Response>}
 */
function createLocalFetch({ getPinned = () => null, setPinned = () => {}, caFile = () => "" } = {}) {
  let readFile = null;                                   // {file, mtimeMs, pem}: the caFile as last read
  const agents = new Map();                              // the authority's PEM -> an agent with its trust store

  function authorities() {
    const file = String(caFile() || "").trim();
    if (file) {
      const mtimeMs = fs.statSync(file).mtimeMs;
      if (!readFile || readFile.file !== file || readFile.mtimeMs !== mtimeMs) {
        readFile = { file, mtimeMs, pem: fs.readFileSync(file, "utf8") };
      }
      return { pem: readFile.pem, fixed: true };
    }
    const pinned = getPinned();
    return { pem: pinned || null, fixed: false };
  }

  /**
   * The keep-alive agent that verifies with this authority (and the system's); one per authority, made once. Its
   * idle connections close after IDLE_MS, before the engine's own 5 s (a reused connection the engine is closing
   * would fail the request). An agent no longer used is dropped, never destroyed: a stream still running on it ends
   * normally, and its idle connections close by themselves.
   */
  function agentFor(authority) {
    const key = authority || "";
    let agent = agents.get(key);
    if (!agent) {
      if (agents.size >= MAX_AGENTS) agents.delete(agents.keys().next().value);      // the oldest authority
      const ca = authority ? [...tls.rootCertificates, authority] : undefined;      // undefined: the system's alone
      agent = new https.Agent({ keepAlive: true, scheduling: "lifo", timeout: IDLE_MS,
        secureContext: tls.createSecureContext({ ca }) });
      agents.set(key, agent);
    }
    return agent;
  }

  async function pin(url) {
    const origin = new URL(url).origin;
    const incoming = await send(`${origin}${AUTHORITY_PATH}`, { method: "GET", headers: {}, bytes: null },
      { rejectUnauthorized: false }, null);              // loopback only (checked by the caller)
    const text = await readAll(incoming);
    if (incoming.statusCode !== 200 || !text.includes("BEGIN CERTIFICATE") || text.includes("PRIVATE KEY")) {
      throw new Error(`no local certificate authority at ${origin}${AUTHORITY_PATH} (HTTP ${incoming.statusCode})`);
    }
    await setPinned(text);
    return text;
  }

  return async function localFetch(url, init = {}) {
    const encoded = await encode(url, init);
    if (new URL(url).protocol !== "https:") return toResponse(await send(url, encoded, {}, init.signal));
    const loopback = isLoopback(url);
    let { pem, fixed } = authorities();
    if (!pem && !fixed && loopback) pem = await pin(url);
    const options = (authority) => ({ agent: agentFor(authority), rejectUnauthorized: true });   // always verified
    try {
      return toResponse(await send(url, encoded, options(pem), init.signal));
    } catch (error) {
      if (!loopback || fixed || !TLS_ERRORS.has(error && error.code)) throw error;
      // the engine made a new local authority: pinned again from this computer, then verified as before
      const fresh = await pin(url);
      return toResponse(await send(url, encoded, options(fresh), init.signal));
    }
  };
}

module.exports = { createLocalFetch, isLoopback, AUTHORITY_PATH };

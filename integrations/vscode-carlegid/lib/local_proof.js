/**
 * The local owner key (SEC-16b, engine/security/auth/local_proof.py).
 *
 * With the engine's server.local_owner_proof on, a request from this computer is its owner only when it carries
 * "X-CarlEgid-Local-Proof: <key>", the key of <data_dir>/run/local_owner.key that only this computer's user can read.
 * The extension reads it and sends it to an engine on the loopback only (never to another host), never shows or logs
 * it. Where the file is: CARLEGID_LOCAL_KEY_FILE, else the file named by the engine that installed the extension
 * (lib/engine_ports.json "local_key_file"), else the data folder of the engine folder the extension runs from. The
 * file is read again only when it changes (one stat per request): a new key needs no reload of the window.
 * A browser cannot read the key: interfaceAddress() asks the engine for a one-time code (POST /api/auth/local/code,
 * as the launchers do) and opens the interface at #local_code=<code>&next=<route> (interface/js/api/local_session.js).
 *
 * Pure Node module: no VS Code dependency (tested with `node --test`).
 */

"use strict";

const fs = require("node:fs");
const path = require("node:path");

const HEADER = "X-CarlEgid-Local-Proof";
const KEY_PATTERN = /^[A-Za-z0-9_-]{40,128}$/;

function packagedKeyFile() {
  try { return String(require("./engine_ports.json").local_key_file || ""); } catch (_) { return ""; }
}

/** The key file of this computer's engine. */
function keyFile({ env = process.env, packaged = packagedKeyFile(), extensionDir = path.join(__dirname, "..") } = {}) {
  return String(env.CARLEGID_LOCAL_KEY_FILE || "").trim() || packaged
    || path.join(extensionDir, "..", "..", "data", "run", "local_owner.key");
}

class LocalKey {
  /** @param {string} file @param {typeof fs} [fsImpl] */
  constructor(file, fsImpl = fs) {
    this.file = file;
    this.fs = fsImpl;
    this.stamp = null;
    this.key = null;
  }

  /** The key, or null when the file is missing, unreadable or not a key. */
  current() {
    let status;
    try {
      status = this.fs.statSync(this.file);
    } catch (_) {
      this.stamp = null;
      this.key = null;
      return null;
    }
    const stamp = `${status.mtimeMs}:${status.size}:${status.ino}`;
    if (stamp !== this.stamp) {
      let text = "";
      try { text = String(this.fs.readFileSync(this.file, "utf8")).trim(); } catch (_) { /* unreadable: no key */ }
      this.stamp = stamp;
      this.key = KEY_PATTERN.test(text) ? text : null;
    }
    return this.key;
  }
}

const CODE_PATTERN = /^[A-Za-z0-9_-]{16,128}$/;
const ROUTE_PATTERN = /^\/[A-Za-z0-9\/_.-]{0,256}$/;     // the interface's rule (local_session.js safeRoute)
const CODE_TIMEOUT_MS = 3000;

/**
 * A one-time code for this computer's browser (POST /api/auth/local/code with the key, as the launchers ask), or null:
 * the engine does not ask for the proof ({required: false}), there is no key, the engine is another host (the key never
 * leaves this computer), or anything fails. Never throws.
 * @param {{ engineBase: string, key: () => string|null, isLoopback: (url: string) => boolean, fetchImpl: Function,
 *           timeoutMs?: number }} options
 * @returns {Promise<string|null>}
 */
async function signInCode({ engineBase, key, isLoopback, fetchImpl, timeoutMs = CODE_TIMEOUT_MS }) {
  let secret = null;
  try {
    secret = isLoopback(engineBase) ? key() : null;
  } catch (_) { /* unreadable: no code */ }
  if (!secret) return null;
  try {
    const response = await fetchImpl(`${String(engineBase).replace(/\/+$/, "")}/api/auth/local/code`, {
      method: "POST", headers: { "Content-Type": "application/json", [HEADER]: secret }, body: "{}",
      signal: AbortSignal.timeout(timeoutMs),
    });
    if (!response || !response.ok) return null;
    const answer = await response.json();
    const code = answer && answer.required !== false && typeof answer.code === "string" ? answer.code : "";
    return CODE_PATTERN.test(code) ? code : null;
  } catch (_) {
    return null;
  }
}

/**
 * The address that opens the interface at `route` (a hash route: "/c/<id>", "/board", "" = home): with a one-time
 * code (signInCode) so that this computer's browser is the owner when server.local_owner_proof asks for it, else the
 * plain address, exactly as before. Never throws.
 * @param {{ interfaceBase: string, engineBase: string, route?: string, key: () => string|null,
 *           isLoopback: (url: string) => boolean, fetchImpl: Function, timeoutMs?: number }} options
 * @returns {Promise<string>}
 */
async function interfaceAddress({ interfaceBase, route = "", ...asking }) {
  const base = String(interfaceBase || "");                 // as app.interfaceUrl: the plain address unchanged
  const plain = route ? `${base}/#${route}` : base;
  if (route && (!ROUTE_PATTERN.test(route) || route.includes("//"))) return plain;   // never a route the page refuses
  const code = await signInCode(asking);
  return code ? `${base}/#local_code=${code}${route ? `&next=${route}` : ""}` : plain;
}

module.exports = { HEADER, LocalKey, keyFile, interfaceAddress, signInCode };

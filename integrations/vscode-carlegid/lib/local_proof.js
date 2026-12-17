/**
 * The local owner key (SEC-16b, engine/security/auth/local_proof.py).
 *
 * With the engine's server.local_owner_proof on, a request from this computer is its owner only when it carries
 * "X-CarlEgid-Local-Proof: <key>", the key of <data_dir>/run/local_owner.key that only this computer's user can read.
 * The extension reads it and sends it to an engine on the loopback only (never to another host), never shows or logs
 * it. Where the file is: CARLEGID_LOCAL_KEY_FILE, else the file named by the engine that installed the extension
 * (lib/engine_ports.json "local_key_file"), else the data folder of the engine folder the extension runs from. The
 * file is read again only when it changes (one stat per request): a new key needs no reload of the window.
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

module.exports = { HEADER, LocalKey, keyFile };

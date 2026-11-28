/**
 * CarlEgid's version ("G:001.0001": major.minor, the repository's VERSION file; the engine serves it at
 * GET /api/version -> {"version": ...}) and the one this extension was built against (lib/carlegid_version.js,
 * written from config/VERSION by scripts/dev/bump_version.py and committed, so no build step is needed).
 *
 *   parse("G:001.0001") -> {major: 1, minor: 1} (null when it is not a version)
 *   compare(a, b)       -> -1 / 0 / 1, numerically on major then minor (null when either cannot be read)
 *   olderThanEngine(engineVersion) -> true when the engine is newer than the extension: time to update it
 *
 * Pure module (tested with `node --test`).
 */

"use strict";

const { CARLEGID_VERSION } = require("./carlegid_version");

const PATTERN = /^\s*G:(\d+)\.(\d+)\s*$/i;

function parse(text) {
  const found = PATTERN.exec(String(text || ""));
  return found ? { major: Number(found[1]), minor: Number(found[2]) } : null;
}

function compare(a, b) {
  const left = parse(a);
  const right = parse(b);
  if (!left || !right) return null;
  if (left.major !== right.major) return left.major < right.major ? -1 : 1;
  if (left.minor !== right.minor) return left.minor < right.minor ? -1 : 1;
  return 0;
}

function olderThanEngine(engineVersion, built = CARLEGID_VERSION) {
  return compare(built, engineVersion) === -1;
}

/** The engine's version ("" when the engine has no /api/version: an older one; nothing is shown then). */
async function engineVersion(client) {
  try {
    const answer = await client.request("/api/version");
    return answer && parse(answer.version) ? String(answer.version).trim() : "";
  } catch (error) {
    if (error && (error.status === 404 || error.status === 405)) return "";
    throw error;
  }
}

module.exports = { parse, compare, olderThanEngine, engineVersion, BUILT_AGAINST: CARLEGID_VERSION };

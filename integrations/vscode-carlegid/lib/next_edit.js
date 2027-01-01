/**
 * Jump to the next edit, the pure part: which documents are looked at, the results of the engine kept per document
 * version, and the order of the places to update (the certain callers first, as the engine sends them).
 *
 * The engine (POST /api/editor/next-edit) compares the open file with its last commit and lists the callers a changed
 * signature left behind: the same analysis the coding agent gets after its own edits (signature watch).
 *
 * Pure module: no VS Code dependency (tested with `node --test`).
 */

"use strict";

// The languages the engine's signature watch reads (engine/coding/assist/signature_watch/signatures.py)
const SUFFIXES = new Set([".py", ".pyi", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".mts", ".cts", ".tsx", ".go"]);
const LIMITS = { idleMs: 700, maxChars: 200_000, results: 8, targets: 20 };

function suffixOf(fsPath) {
  const name = String(fsPath || "").split(/[\\/]/).pop();
  const dot = name.lastIndexOf(".");
  return dot > 0 ? name.slice(dot).toLowerCase() : "";
}

/** Only saved-to-disk code files of a language the engine reads, not too large. */
function eligible(scheme, fsPath, length = 0) {
  return scheme === "file" && SUFFIXES.has(suffixOf(fsPath)) && Number(length) <= LIMITS.maxChars;
}

/** "main.py:4" */
function placeOf(target) {
  return `${target.rel || String(target.path || "").split(/[\\/]/).pop()}:${target.line}`;
}

/**
 * The results of the engine, one per document (by uri), each for one version of it. A result is stale when its
 * document changed, or a file it points into changed (a caller was fixed): stale results are never shown nor jumped
 * to before being asked again.
 */
class NextEditResults {
  constructor(limit = LIMITS.results) {
    this.limit = limit;
    this.byUri = new Map();            // uri -> {uri, version, path, targets, changes, stale, index}
  }

  /** The result of exactly this version (the cache: no new request), or null. */
  fresh(uri, version) {
    const result = this.byUri.get(uri);
    return result && !result.stale && result.version === version ? result : null;
  }

  put(uri, version, path, answer) {
    this.byUri.delete(uri);            // most recent last
    const targets = Array.isArray(answer && answer.targets) ? answer.targets.slice(0, LIMITS.targets) : [];
    const changes = Array.isArray(answer && answer.changes) ? answer.changes : [];
    const result = { uri, version, path, targets, changes, stale: false, index: 0 };
    this.byUri.set(uri, result);
    while (this.byUri.size > this.limit) this.byUri.delete(this.byUri.keys().next().value);
    return result;
  }

  drop(uri) {
    this.byUri.delete(uri);
  }

  clear() {
    this.byUri.clear();
  }

  /**
   * A document changed: its own result and every result pointing into it become stale. Returns the uris to ask
   * again (the changed document first).
   */
  invalidate(uri, path) {
    const again = [];
    for (const result of this.byUri.values()) {
      if (result.uri === uri || result.targets.some((target) => target.path === path)) {
        result.stale = true;
        again.push(result.uri);
      }
    }
    return again.sort((a, b) => (a === uri ? -1 : b === uri ? 1 : 0));
  }

  /** The places to update now: the active document's own, else the most recent result that has some. */
  current(activeUri) {
    const own = this.byUri.get(activeUri);
    if (own && !own.stale && own.targets.length) return own;
    const results = [...this.byUri.values()].reverse();
    return results.find((result) => !result.stale && result.targets.length) || null;
  }

  /** Whether some result is stale (a jump asks again first). */
  anyStale() {
    return [...this.byUri.values()].some((result) => result.stale);
  }

  /** The next place of a result, in order, round and round. */
  static next(result) {
    if (!result || !result.targets.length) return null;
    const target = result.targets[result.index % result.targets.length];
    result.index = (result.index + 1) % result.targets.length;
    return target;
  }
}

module.exports = { SUFFIXES, LIMITS, eligible, placeOf, suffixOf, NextEditResults };

/**
 * Hunks of a file change: computation (line diff), ids, application and rejection.
 *
 * The shape is the one of the engine (engine/integrations/editor_review/), so the extension can use either
 * the hunks listed by the engine (preferred: the engine validates every rejection against the restore point)
 * or compute them locally:
 *   { id, old_start, old_lines, new_start, new_lines, removed: [lines], added: [lines] }
 *   - lines keep their line endings ("\n", "\r\n"): reverting a hunk restores the original byte for byte;
 *   - old_start / new_start are 1-based; for an empty range they are the position where the lines would be;
 *   - id = FNV-1a 32 bit (hex) of "<old_start>\0<removed joined>\0<added joined>" (same formula as the engine).
 *
 * Diff: common prefix/suffix trimmed, then Myers' O(ND) algorithm on the middle; when the middle needs more than
 * MAX_EDIT_DISTANCE edits it becomes one "replace" hunk (bounded time and memory on huge rewrites).
 *
 * Pure module: no VS Code dependency (tested with `node --test`).
 */

"use strict";

const MAX_EDIT_DISTANCE = 2000;

/** Lines with their endings (only "\n" separates lines). */
function splitLines(text) {
  if (text === null || text === undefined || text === "") return [];
  return String(text).match(/[^\n]*\n|[^\n]+$/g) || [];
}

function utf8Bytes(text) {
  if (typeof TextEncoder !== "undefined") return new TextEncoder().encode(text);
  return Buffer.from(text, "utf8");                       // very old runtimes
}

/** FNV-1a 32 bit of the UTF-8 bytes, 8 hex digits (same as the engine). */
function fnv1a(text) {
  let hash = 0x811c9dc5;
  for (const byte of utf8Bytes(String(text))) {
    hash ^= byte;
    hash = Math.imul(hash, 0x01000193) >>> 0;
  }
  return hash.toString(16).padStart(8, "0");
}

function hunkId(oldStart, removed, added) {
  return fnv1a(`${oldStart}\0${removed.join("")}\0${added.join("")}`);
}

/** Myers' shortest edit script between two arrays of lines: list of ["equal"|"delete"|"insert"] ops, or null. */
function myers(a, b, maxD) {
  const n = a.length;
  const m = b.length;
  const max = n + m;
  const offset = max + 1;
  const v = new Int32Array(2 * max + 3);
  const trace = [];
  for (let d = 0; d <= max; d += 1) {
    if (d > maxD) return null;
    trace.push({ lo: -d - 1, data: v.slice(offset - d - 1, offset + d + 2) });
    for (let k = -d; k <= d; k += 2) {
      let x = (k === -d || (k !== d && v[offset + k - 1] < v[offset + k + 1])) ? v[offset + k + 1] : v[offset + k - 1] + 1;
      let y = x - k;
      while (x < n && y < m && a[x] === b[y]) { x += 1; y += 1; }
      v[offset + k] = x;
      if (x >= n && y >= m) return backtrack(trace, n, m);
    }
  }
  return null;
}

function backtrack(trace, n, m) {
  const ops = [];
  let x = n;
  let y = m;
  for (let d = trace.length - 1; d >= 0; d -= 1) {
    const snap = trace[d];
    const get = (k) => snap.data[k - snap.lo];
    const k = x - y;
    const prevK = (k === -d || (k !== d && get(k - 1) < get(k + 1))) ? k + 1 : k - 1;
    const prevX = get(prevK);
    const prevY = prevX - prevK;
    while (x > prevX && y > prevY) { ops.push("equal"); x -= 1; y -= 1; }
    if (d > 0) ops.push(x === prevX ? "insert" : "delete");
    x = prevX;
    y = prevY;
  }
  return ops.reverse();
}

/** Opcodes as difflib: [tag, i1, i2, j1, j2] with tag equal | replace | delete | insert. */
function opcodes(a, b) {
  let prefix = 0;
  while (prefix < a.length && prefix < b.length && a[prefix] === b[prefix]) prefix += 1;
  let suffix = 0;
  while (suffix < a.length - prefix && suffix < b.length - prefix
         && a[a.length - 1 - suffix] === b[b.length - 1 - suffix]) suffix += 1;
  const midA = a.slice(prefix, a.length - suffix);
  const midB = b.slice(prefix, b.length - suffix);
  let ops = myers(midA, midB, MAX_EDIT_DISTANCE);
  if (ops === null) ops = [...midA.map(() => "delete"), ...midB.map(() => "insert")];
  const result = [];
  if (prefix) result.push(["equal", 0, prefix, 0, prefix]);
  let i = prefix;
  let j = prefix;
  let index = 0;
  while (index < ops.length) {
    if (ops[index] === "equal") {
      const i1 = i;
      const j1 = j;
      while (index < ops.length && ops[index] === "equal") { i += 1; j += 1; index += 1; }
      result.push(["equal", i1, i, j1, j]);
      continue;
    }
    const i1 = i;
    const j1 = j;
    while (index < ops.length && ops[index] !== "equal") {
      if (ops[index] === "delete") i += 1; else j += 1;
      index += 1;
    }
    const tag = i > i1 && j > j1 ? "replace" : i > i1 ? "delete" : "insert";
    result.push([tag, i1, i, j1, j]);
  }
  if (suffix) result.push(["equal", a.length - suffix, a.length, b.length - suffix, b.length]);
  return result;
}

/** Hunks that turn the original into the current text (null text = file missing). */
function computeHunks(original, current) {
  const a = splitLines(original);
  const b = splitLines(current);
  const hunks = [];
  for (const [tag, i1, i2, j1, j2] of opcodes(a, b)) {
    if (tag === "equal") continue;
    const removed = a.slice(i1, i2);
    const added = b.slice(j1, j2);
    hunks.push({ id: hunkId(i1 + 1, removed, added), old_start: i1 + 1, old_lines: i2 - i1,
      new_start: j1 + 1, new_lines: j2 - j1, removed, added });
  }
  return hunks;
}

function sameLines(lines, start, expected) {
  if (start < 0 || start + expected.length > lines.length) return false;
  return expected.every((line, index) => lines[start + index] === line);
}

class StaleHunkError extends Error {
  constructor(message) {
    super(message);
    this.code = "stale";
  }
}

/** The current text with this hunk back to its original lines (StaleHunkError when the hunk does not match). */
function revertHunk(original, current, hunk) {
  const a = splitLines(original);
  const b = splitLines(current);
  const removed = hunk.removed || [];
  const added = hunk.added || [];
  if (hunk.old_start < 1 || !sameLines(a, hunk.old_start - 1, removed)) {
    throw new StaleHunkError("The hunk does not match the original");
  }
  if (hunk.new_start < 1 || !sameLines(b, hunk.new_start - 1, added)) {
    throw new StaleHunkError("The file changed since the hunk was computed");
  }
  return [...b.slice(0, hunk.new_start - 1), ...removed, ...b.slice(hunk.new_start - 1 + added.length)].join("");
}

/** Several hunks reverted at once (from the bottom up, so positions stay valid). */
function revertHunks(original, current, hunks) {
  let text = current;
  for (const hunk of [...hunks].sort((x, y) => y.new_start - x.new_start)) {
    const b = splitLines(text);
    if (!sameLines(b, hunk.new_start - 1, hunk.added || [])) throw new StaleHunkError("Overlapping or stale hunks");
    text = [...b.slice(0, hunk.new_start - 1), ...(hunk.removed || []), ...b.slice(hunk.new_start - 1 + (hunk.added || []).length)].join("");
  }
  return text;
}

/** The hunks applied to the original (forward): applyHunks(o, computeHunks(o, c)) === c. */
function applyHunks(original, hunks) {
  const a = splitLines(original);
  const out = [];
  let position = 0;                                       // next original line to copy (0-based)
  for (const hunk of [...hunks].sort((x, y) => x.old_start - y.old_start)) {
    const start = hunk.old_start - 1;
    if (start < position || !sameLines(a, start, hunk.removed || [])) throw new StaleHunkError("Hunk does not apply");
    out.push(...a.slice(position, start), ...(hunk.added || []));
    position = start + (hunk.removed || []).length;
  }
  out.push(...a.slice(position));
  return out.join("");
}

/** 0-based line range of the hunk in the CURRENT file (a pure deletion: the line where the text was). */
function currentRange(hunk) {
  const start = Math.max(0, hunk.new_start - 1);
  return { start, end: hunk.new_lines ? start + hunk.new_lines - 1 : start, deletion: !hunk.new_lines };
}

/** "@@ -12,3 +12,5 @@" */
function hunkHeader(hunk) {
  return `@@ -${hunk.old_start},${hunk.old_lines} +${hunk.new_start},${hunk.new_lines} @@`;
}

/** One-line preview of a hunk for lists ("+ def greet():" or "- old line"). */
function hunkPreview(hunk, width = 60) {
  const pick = (hunk.added || []).find((line) => line.trim()) || (hunk.removed || []).find((line) => line.trim()) || "";
  const sign = (hunk.added || []).includes(pick) ? "+" : "-";
  const text = pick.replace(/\r?\n$/, "").trim();
  return text ? `${sign} ${text.length > width ? `${text.slice(0, width - 1)}…` : text}` : sign;
}

/** {added, removed, pending} counts of a list of hunks (status "accepted" ones are not pending). */
function summarize(hunks) {
  return {
    added: hunks.reduce((sum, h) => sum + (h.new_lines || 0), 0),
    removed: hunks.reduce((sum, h) => sum + (h.old_lines || 0), 0),
    pending: hunks.filter((h) => h.status !== "accepted").length,
  };
}

module.exports = {
  MAX_EDIT_DISTANCE, splitLines, fnv1a, hunkId, opcodes, computeHunks, revertHunk, revertHunks, applyHunks,
  currentRange, hunkHeader, hunkPreview, summarize, StaleHunkError,
};

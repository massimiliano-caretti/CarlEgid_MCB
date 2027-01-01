/**
 * Live diffs while CarlEgid writes: the change a file-editing tool call is about to make, computed from the
 * call's arguments (streamed by the engine as the "tool_call" event, before the tool runs and while its
 * permission is asked) and the current text of the file.
 *
 * Same replacement rules as the engine's edit tools (engine/tools/files/edit.py apply_replacement) for the cases a
 * preview can reproduce exactly: exact fragment (unique, or replace_all), anchored HEAD[upto]TAIL fragments,
 * CRLF files edited with "\n" endings. When the engine would use its whitespace-tolerant match (or the edit would
 * fail) there is no preview: the review shows the real change once the tool has written it.
 *
 * Pure module: no VS Code dependency (tested with `node --test`).
 */

"use strict";

const hunks = require("./hunks");

const EDIT_TOOLS = new Set(["edit_file", "multi_edit", "write_file"]);
const UPTO_MARKER = "[upto]";

function count(text, fragment) {
  if (!fragment) return 0;
  let found = 0;
  let index = text.indexOf(fragment);
  while (index >= 0) {
    found += 1;
    index = text.indexOf(fragment, index + fragment.length);
  }
  return found;
}

function uptoSpan(content, oldText) {
  if (count(oldText, UPTO_MARKER) !== 1) return null;
  const at = oldText.indexOf(UPTO_MARKER);
  const head = oldText.slice(0, at);
  const tail = oldText.slice(at + UPTO_MARKER.length).replace(/^[\r\n]+/, "");
  if (!head.trim() || !tail.trim() || count(content, head) !== 1) return null;
  const start = content.indexOf(head);
  const afterHead = start + head.length;
  const rest = content.slice(afterHead);
  if (count(rest, tail) !== 1) return null;
  return [start, afterHead + rest.indexOf(tail) + tail.length];
}

/** One replacement on "\n" text; null when the engine would not apply it exactly this way. */
function replaceOnce(content, oldText, newText, replaceAll) {
  const old = String(oldText || "").replace(/\r\n/g, "\n");
  const replacement = String(newText ?? "").replace(/\r\n/g, "\n");
  if (!old || old === replacement) return null;
  const found = count(content, old);
  if (old.includes(UPTO_MARKER) && found !== 1) {
    if (replaceAll) return null;
    const span = uptoSpan(content, old);
    return span ? content.slice(0, span[0]) + replacement + content.slice(span[1]) : null;
  }
  if (found === 1) return content.replace(old, () => replacement);
  if (found > 1 && replaceAll) return content.split(old).join(replacement);
  return null;
}

/**
 * The text the file will have after the tool call, or null (not an editing tool, or not previewable).
 * @param {string} name tool name
 * @param {object} args tool arguments
 * @param {string|null} current current text of the file (null = the file does not exist)
 */
function proposedText(name, args, current) {
  if (!EDIT_TOOLS.has(name) || !args || typeof args !== "object") return null;
  if (name === "write_file") return typeof args.content === "string" ? args.content : null;
  if (current === null || current === undefined) return null;
  const crlf = current.includes("\r\n");
  let content = crlf ? current.replace(/\r\n/g, "\n") : current;
  const edits = name === "edit_file" ? [args] : (Array.isArray(args.edits) ? args.edits : []);
  if (!edits.length) return null;
  for (const edit of edits) {
    if (!edit || typeof edit !== "object") return null;
    const next = replaceOnce(content, edit.old_text, edit.new_text, Boolean(edit.replace_all));
    if (next === null) return null;
    content = next;
  }
  return crlf ? content.replace(/\n/g, "\r\n") : content;
}

/** {path, proposed, hunks} for a tool call on a file, or null. */
function preview(name, args, current) {
  const target = args && typeof args.path === "string" ? args.path.trim() : "";
  if (!target) return null;
  const proposed = proposedText(name, args, current);
  if (proposed === null || proposed === current) return null;
  return { path: target, proposed, hunks: hunks.computeHunks(current === undefined ? null : current, proposed) };
}

/** Inline markers of the pending hunks: [{line, deleted: [lines], added: [lines]}] in the CURRENT file's lines. */
function markers(pendingHunks) {
  return (pendingHunks || []).map((hunk) => ({
    line: Math.max(0, hunk.old_start - 1),
    removedLines: hunk.old_lines,
    removed: hunk.removed.map((l) => l.replace(/\r?\n$/, "")),
    added: hunk.added.map((l) => l.replace(/\r?\n$/, "")),
  }));
}

/**
 * The text of the file BEFORE an edit call that was already applied (current = the file now): the edits undone in
 * reverse order. Null when it cannot be rebuilt (a write_file, or the file changed since): the caller falls back
 * on the review's restore point.
 */
function previousText(name, args, current) {
  if (name === "write_file" || !EDIT_TOOLS.has(name) || !args || typeof args !== "object") return null;
  if (current === null || current === undefined) return null;
  const crlf = current.includes("\r\n");
  let content = crlf ? current.replace(/\r\n/g, "\n") : current;
  const edits = name === "edit_file" ? [args] : (Array.isArray(args.edits) ? args.edits : []);
  if (!edits.length) return null;
  for (const edit of [...edits].reverse()) {
    if (!edit || typeof edit !== "object" || String(edit.old_text || "").includes(UPTO_MARKER)) return null;
    const next = replaceOnce(content, edit.new_text, edit.old_text, Boolean(edit.replace_all));
    if (next === null) return null;
    content = next;
  }
  return crlf ? content.replace(/\n/g, "\r\n") : content;
}

module.exports = { EDIT_TOOLS, proposedText, previousText, preview, markers, replaceOnce };

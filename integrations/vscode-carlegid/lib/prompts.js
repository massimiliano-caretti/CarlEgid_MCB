/**
 * Requests sent to CarlEgid by the code actions and commands of the extension.
 *
 * The message carries the editor context explicitly (file, lines, selection, diagnostics) so the request is
 * self-contained in the chat history; the same context also goes to POST /api/editor/context.
 * The requests are in English (the model's working language); CarlEgid answers in the language of the
 * interface (the "language" field of /api/chat).
 *
 * Pure module: no VS Code dependency (tested with `node --test`).
 */

"use strict";

const MAX_SELECTION_CHARS = 6000;
const MAX_DIAGNOSTICS = 12;

const ACTIONS = {
  explain: "Explain what this code does, step by step, and point out anything surprising. Do not change any file.",
  refactor: "Refactor this code to make it clearer and simpler without changing its behaviour. Keep the public "
    + "interface, then run the relevant tests.",
  tests: "Write tests for this code (cover the normal cases, the edge cases and the error paths), put them where "
    + "the project keeps its tests and run them.",
  bugs: "Find bugs in this code: check edge cases, error handling, off-by-one errors, resource leaks and wrong "
    + "assumptions. Report each problem with its line and a concrete failing input; do not change files unless "
    + "I ask.",
  fix: "Fix this problem reported by the editor. Find the root cause, make the smallest correct change and verify it.",
};

function fence(text, language) {
  const body = String(text || "");
  // longer than any run of backticks in the text, so the block cannot be closed from inside
  const longest = Math.max(0, ...(body.match(/`+/g) || []).map((run) => run.length));
  const ticks = "`".repeat(Math.max(3, longest + 1));
  return `${ticks}${language || ""}\n${body}\n${ticks}`;
}

function diagnosticLine(d) {
  const where = `${d.file || ""}${d.line ? `:${d.line}` : ""}`;
  return `- ${where} [${d.severity || "error"}] ${String(d.message || "").slice(0, 300)}${d.source ? ` (${d.source})` : ""}`;
}

/**
 * The message of a code action.
 * @param {string} kind explain | refactor | tests | bugs | fix
 * @param {{file, language, selection, startLine, endLine, diagnostics}} context
 */
function buildActionPrompt(kind, context) {
  const task = ACTIONS[kind];
  if (!task) throw new Error(`Unknown action: ${kind}`);
  const parts = [task];
  const file = context.file || "";
  if (file) {
    const lines = context.startLine ? ` (lines ${context.startLine}-${context.endLine || context.startLine})` : "";
    parts.push(`File: ${file}${lines}`);
  }
  const selection = String(context.selection || "");
  if (selection.trim()) {
    const shown = selection.length > MAX_SELECTION_CHARS ? `${selection.slice(0, MAX_SELECTION_CHARS)}\n… (selection truncated)` : selection;
    parts.push(fence(shown, context.language));
  }
  const diagnostics = (context.diagnostics || []).slice(0, MAX_DIAGNOSTICS);
  if (diagnostics.length) parts.push(`Problems reported by the editor:\n${diagnostics.map(diagnosticLine).join("\n")}`);
  return parts.join("\n\n");
}

function workspaceVerificationPrompt(folder) {
  return "Verify this workspace" + (folder ? ` (${folder})` : "") + ": run the test suite and the static and security "
    + "checks of the project, then report every problem with its file:line. Do not change any file.";
}

function runTestsPrompt(testIds) {
  const ids = (testIds || []).filter(Boolean);
  if (!ids.length) return "Run the tests of this project with run_tests and report the results. Do not change any file.";
  return `Run these tests with run_tests and report the results (do not change any file):\n${ids.slice(0, 40).map((id) => `- ${id}`).join("\n")}`;
}

module.exports = { ACTIONS, buildActionPrompt, workspaceVerificationPrompt, runTestsPrompt, MAX_SELECTION_CHARS };

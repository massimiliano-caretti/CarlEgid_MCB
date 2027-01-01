/**
 * Data of the Problems panel (diagnostics) and of the Testing view, from the engine feeds:
 *   GET /api/editor/diagnostics/{chat}   problems with file:line found by the verification
 *   GET /api/editor/evidence/{chat}      test runs with per-test results
 * With an older engine (no feeds) the same data is derived from the verification card of the chat
 * (diagnosticsFromCard / evidenceFromCard mirror engine/integrations/editor_review/).
 *
 * Pure module: no VS Code dependency (tested with `node --test`).
 */

"use strict";

const ERROR_LEVELS = new Set(["error", "critical", "high", "blocker", "fatal", "e"]);
const WARNING_LEVELS = new Set(["warning", "warn", "medium", "moderate", "w"]);
const HINT_LEVELS = new Set(["hint", "note", "style", "convention"]);
const INTERJECTION_PREFIX = "[Message sent while you were working]";

function severityOf(value, blocking = false) {
  if (blocking) return "error";
  const text = String(value || "").trim().toLowerCase();
  if (ERROR_LEVELS.has(text)) return "error";
  if (WARNING_LEVELS.has(text)) return "warning";
  if (HINT_LEVELS.has(text)) return "hint";
  return "information";
}

/** Index of vscode.DiagnosticSeverity (Error 0, Warning 1, Information 2, Hint 3). */
function severityIndex(severity) {
  return { error: 0, warning: 1, information: 2, hint: 3 }[severity] ?? 2;
}

function isAbsolute(path) {
  return /^([a-zA-Z]:[\\/]|[\\/])/.test(String(path));
}

function joinPath(root, path) {
  if (!root || isAbsolute(path)) return String(path);
  return `${String(root).replace(/[\\/]+$/, "")}/${String(path).replace(/^\.\//, "")}`;
}

function lineOf(value) {
  const line = Number.parseInt(value, 10);
  return Number.isFinite(line) && line > 0 ? line : 1;
}

/** Problems with a location in a verification card (same rules as the engine feed). */
function diagnosticsFromCard(card, root) {
  if (!card) return [];
  const rows = [];
  const add = (file, line, severity, message, source, code = "") => {
    if (!file || !String(message || "").trim()) return;
    rows.push({ file: joinPath(root, file), relative: String(file), line: lineOf(line), severity,
      message: String(message).trim().slice(0, 1000), source, code: String(code || "") });
  };
  for (const p of (card.static && card.static.problems) || []) {
    add(p.file, p.line, severityOf(p.severity || "warning"), p.message, `CarlEgid ${p.tool || "static"}`.trim(), p.code);
  }
  const security = card.security || {};
  for (const item of security.sast || []) {
    add(item.file, item.line, severityOf(item.severity, Boolean(item.blocking)),
      `${item.message || ""}${item.advice ? ` (${item.advice})` : ""}`, `CarlEgid security ${item.tool || ""}`.trim(), item.rule);
  }
  for (const item of security.secrets || []) {
    if (item.allowed) continue;
    add(item.file, item.line, "error", `Possible secret: ${item.description || item.rule || ""} ${item.masked || ""}`.trim(),
      "CarlEgid security", item.rule);
  }
  for (const f of card.findings || []) {
    let message = String(f.message || "");
    if (f.evidence) message += ` — ${f.evidence}`;
    if (f.sent_to_fix) message += " [sent to the agent to fix]";
    add(f.file, f.line, severityOf(f.severity), message, f.source === "reviewer" ? "CarlEgid review" : "CarlEgid verification", f.category);
  }
  for (const m of (card.mutation && card.mutation.surviving) || []) {
    add(m.file, m.line, "information", `Surviving mutant (${m.operator || ""}): ${m.mutation || ""} — no test noticed this change`,
      "CarlEgid mutation");
  }
  for (const item of card.uncovered || []) {
    const match = String(item).match(/^(.*?):(\d+)(?:-(\d+))?$/);
    if (match) add(match[1], match[2], "hint", "Changed lines not executed by any test", "CarlEgid coverage");
  }
  const seen = new Set();
  return rows.filter((row) => {
    const key = `${row.file}\0${row.line}\0${row.message}`;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

/** Rows grouped by absolute file path: Map(file -> rows). */
function groupByFile(rows) {
  const groups = new Map();
  for (const row of rows || []) {
    if (!groups.has(row.file)) groups.set(row.file, []);
    groups.get(row.file).push(row);
  }
  return groups;
}

/** Turns of a chat (a turn starts with a user message that is not an interjection). */
function turnsOf(messages) {
  const turns = [];
  for (const message of messages || []) {
    const starts = message.role === "user" && !String(message.content || "").startsWith(INTERJECTION_PREFIX);
    if (starts || !turns.length) turns.push([]);
    turns[turns.length - 1].push(message);
  }
  return turns;
}

/** Verification card of the latest coding turn (a later coding turn without one clears it). */
function latestVerification(messages) {
  const turns = turnsOf(messages);
  for (let index = turns.length - 1; index >= 0; index -= 1) {
    const cards = turns[index].filter((m) => m.role === "assistant")
      .flatMap((m) => (m.attachments || []).map((a) => ({ card: a, message: m })))
      .filter(({ card }) => card && (card.kind === "verification" || card.kind === "delivery_report"));
    if (!cards.length) continue;
    const verification = cards.filter(({ card }) => card.kind === "verification");
    if (!verification.length) return { card: null, messageId: null };
    const last = verification[verification.length - 1];
    return { card: last.card, messageId: last.message.id };
  }
  return { card: null, messageId: null };
}

/** "tests/test_a.py::TestX::test_y[1]" -> {file: "tests/test_a.py", names: ["TestX", "test_y[1]"]}. */
function splitTestId(testId) {
  const text = String(testId).trim();
  if (text.includes("::")) {
    const [file, ...names] = text.split("::");
    const kept = names.filter(Boolean);
    return { file: file || null, names: kept.length ? kept : [text] };
  }
  const match = text.match(/^(\S+\.[A-Za-z]\w*)\s+>\s+(.+)$/);
  if (match) return { file: match[1], names: match[2].split(" > ").map((s) => s.trim()).filter(Boolean) };
  return { file: null, names: [text] };
}

/** Evidence derived from a verification card only (older engines): failing tests, regressions, red/green, flaky. */
function evidenceFromCard(card, root) {
  const tests = new Map();
  const entry = (id, status) => {
    if (!tests.has(id)) tests.set(id, { id, status, flags: [], message: "" });
    return tests.get(id);
  };
  const cardTests = (card && card.tests) || {};
  for (const id of cardTests.failing || []) entry(String(id), "failed");
  for (const id of cardTests.regressions || []) entry(String(id), "failed").flags.push("regression");
  for (const id of cardTests.pre_existing || []) entry(String(id), "failed").flags.push("pre_existing");
  for (const item of (card && card.red_green) || []) {
    if (item.test) entry(String(item.test), "passed").flags.push(item.status === "proven" ? "proven" : "ineffective");
  }
  for (const id of (card && card.flaky) || []) entry(String(id), "passed").flags.push("flaky");
  const rows = [...tests.values()].map((test) => {
    const { file, names } = splitTestId(test.id);
    return { ...test, file, names, path: file ? joinPath(root, file) : null };
  });
  return { run_id: null, root: root || null, runs: [], tests: rows, summary: card ? cardTests : null };
}

/**
 * Tree of the Testing view: [{id, label, path, children: [{id, label, status, flags, message}]}]; tests without
 * a file go under a group named after the run ("Other tests").
 */
function testTree(evidence, otherLabel = "Other tests") {
  const files = new Map();
  for (const test of (evidence && evidence.tests) || []) {
    const key = test.file || "";
    if (!files.has(key)) {
      files.set(key, { id: key ? `file:${key}` : "file:", label: key || otherLabel, path: test.path || null, file: test.file || null, children: [] });
    }
    const names = test.names && test.names.length ? test.names : [test.id];
    files.get(key).children.push({ id: `test:${test.id}`, testId: test.id, label: names.join(" › "),
      status: test.status, flags: test.flags || [], message: test.message || "" });
  }
  return [...files.values()].sort((a, b) => (a.file ? 0 : 1) - (b.file ? 0 : 1) || a.label.localeCompare(b.label));
}

module.exports = {
  severityOf, severityIndex, joinPath, diagnosticsFromCard, groupByFile, turnsOf, latestVerification, splitTestId,
  evidenceFromCard, testTree,
};

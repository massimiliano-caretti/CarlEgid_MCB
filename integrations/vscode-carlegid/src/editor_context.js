/**
 * Editor context sent to the engine (POST /api/editor/context): workspace, active file, selection, visible
 * lines, errors and open files. CarlEgid uses it in coding requests ("this function", "the error I see").
 * Sent when it changes (debounced) and before every request of the extension.
 *
 * Per-file diagnostics for the engine's edit tools (engine/coding/analysis/edit_lsp.py): when the diagnostics of
 * files change, the next context carries, for each of those files open and saved in the editor, its diagnostics
 * (errors and warnings) with the sha1 of the document's text ("file_diagnostics"), so the engine reads VS Code's
 * own errors for exactly the content it just wrote. The engine cannot ask the extension (no request channel): the
 * extension pushes, soon (FILE_DIAGNOSTICS_DEBOUNCE_MS) when a saved document's diagnostics changed.
 */

"use strict";

const crypto = require("crypto");
const vscode = require("vscode");

const CONTEXT_DEBOUNCE_MS = 1500;
const MAX_SELECTION_CHARS = 4000;
const MAX_DIAGNOSTICS = 40;
const SEVERITIES = ["error", "warning", "info", "hint"];
const FILE_DIAGNOSTICS_DEBOUNCE_MS = 150;
const MAX_PUSHED_FILES = 10;
const MAX_FILE_DIAGNOSTICS = 50;
const MAX_CHANGED_FILES = 100;         // remembered between two contexts (the oldest go first)
const changedFiles = new Map();        // uri string -> uri whose diagnostics changed since the last context

/** The engine's edit_lsp.text_hash: sha1 of the text with LF line ends and no byte order mark. */
function textHash(text) {
  return crypto.createHash("sha1").update(text.replace(/^\uFEFF/, "").replace(/\r\n/g, "\n"), "utf8").digest("hex");
}

function savedDocument(key) {
  const document = vscode.workspace.textDocuments.find((item) => item.uri.toString() === key);
  return document && !document.isDirty ? document : null;
}

/** Diagnostics of the files changed since the last context (saved documents only: they describe the disk). */
function takeFileDiagnostics() {
  const entries = [];
  for (const [key, uri] of [...changedFiles].reverse()) {          // the newest first
    const document = savedDocument(key);
    if (!document || entries.length >= MAX_PUSHED_FILES) continue;
    const diagnostics = vscode.languages.getDiagnostics(uri)
      .filter((d) => d.severity === vscode.DiagnosticSeverity.Error || d.severity === vscode.DiagnosticSeverity.Warning)
      .slice(0, MAX_FILE_DIAGNOSTICS)
      .map((d) => ({
        line: d.range.start.line + 1, severity: SEVERITIES[d.severity] || "info", message: d.message,
        code: d.code && typeof d.code === "object" ? String(d.code.value) : String(d.code ?? ""),
      }));
    entries.push({ file: uri.fsPath, hash: textHash(document.getText()), diagnostics });
  }
  changedFiles.clear();
  return entries;
}

function collectContext(app) {
  const editor = vscode.window.activeTextEditor;
  const context = { workspace: app.workspaceFolder(), open_files: [], diagnostics: [] };
  for (const group of vscode.window.tabGroups.all) {
    for (const tab of group.tabs) {
      if (tab.input && tab.input.uri) context.open_files.push(vscode.workspace.asRelativePath(tab.input.uri));
    }
  }
  if (editor && editor.document.uri.scheme === "file") {
    const document = editor.document;
    context.file = document.uri.fsPath;
    context.language = document.languageId;
    const selection = editor.selection;
    if (!selection.isEmpty) {
      context.selection = {
        start_line: selection.start.line + 1, end_line: selection.end.line + 1,
        text: document.getText(selection).slice(0, MAX_SELECTION_CHARS),
      };
    }
    const visible = editor.visibleRanges[0];
    if (visible) context.visible = { start_line: visible.start.line + 1, end_line: visible.end.line + 1 };
  }
  // Errors and warnings: first those of the active file, then the errors of the other files (the list VS Code
  // gives is in no particular order: without sorting, other files' errors could push the active file's out)
  const activeUri = editor ? editor.document.uri.toString() : null;
  const own = [];
  const others = [];
  for (const [uri, diagnostics] of vscode.languages.getDiagnostics()) {
    const active = uri.toString() === activeUri;
    for (const diagnostic of diagnostics) {
      if (!active && diagnostic.severity !== vscode.DiagnosticSeverity.Error) continue;
      (active ? own : others).push({
        file: vscode.workspace.asRelativePath(uri), line: diagnostic.range.start.line + 1,
        severity: SEVERITIES[diagnostic.severity] || "info", message: diagnostic.message,
        source: diagnostic.source || "",
      });
    }
  }
  context.diagnostics = [...own, ...others].slice(0, MAX_DIAGNOSTICS);
  context.pushes_file_diagnostics = true;
  context.file_diagnostics = takeFileDiagnostics();
  return context;
}

/** Shares the context on every editor change (debounced); the status bar shows when the engine is not reachable. */
function watchContext(app, status) {
  let timer = null;
  const later = (delay) => {
    if (!vscode.workspace.getConfiguration("carlegid").get("shareContext")) return;
    clearTimeout(timer);
    timer = setTimeout(async () => {
      const shared = await app.shareContext();
      status.setReachable(shared);
    }, delay);
  };
  const schedule = () => later(CONTEXT_DEBOUNCE_MS);       // listeners pass an event: never taken as the delay
  // A saved file's diagnostics changed (e.g. CarlEgid just wrote it): the engine may be waiting for them
  const diagnosticsChanged = (event) => {
    let saved = false;
    for (const uri of (event && event.uris) || []) {
      if (uri.scheme !== "file") continue;
      changedFiles.delete(uri.toString());
      changedFiles.set(uri.toString(), uri);
      if (changedFiles.size > MAX_CHANGED_FILES) changedFiles.delete(changedFiles.keys().next().value);
      saved = saved || Boolean(savedDocument(uri.toString()));
    }
    later(saved ? FILE_DIAGNOSTICS_DEBOUNCE_MS : CONTEXT_DEBOUNCE_MS);
  };
  schedule();
  return [
    vscode.window.onDidChangeActiveTextEditor(schedule),
    vscode.window.onDidChangeTextEditorSelection(schedule),
    vscode.window.onDidChangeTextEditorVisibleRanges(schedule),
    vscode.languages.onDidChangeDiagnostics(diagnosticsChanged),
    { dispose: () => clearTimeout(timer) },
  ];
}

module.exports = { collectContext, textHash, watchContext };

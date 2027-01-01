/**
 * Code actions (lightbulb):
 *   on a diagnostic   "Ask CarlEgid to fix this"
 *   on a selection    "CarlEgid: Explain / Refactor / Write tests for this / Find bugs"
 * Each sends a request to CarlEgid with the selection, the file and the diagnostics of the range as editor context
 * (lib/prompts.js), shown in the chat panel.
 */

"use strict";

const vscode = require("vscode");
const { buildActionPrompt } = require("../lib/prompts");

const SEVERITIES = ["error", "warning", "info", "hint"];
const KIND = vscode.CodeActionKind.QuickFix.append("carlegid");
const REFACTOR_KIND = vscode.CodeActionKind.RefactorRewrite.append("carlegid");
const SELECTION_ACTIONS = [
  ["explain", "CarlEgid: Explain this"],
  ["refactor", "CarlEgid: Refactor this"],
  ["tests", "CarlEgid: Write tests for this"],
  ["bugs", "CarlEgid: Find bugs in this"],
];
const MAX_FIX_ACTIONS = 3;

function diagnosticRow(uri, diagnostic) {
  return {
    file: vscode.workspace.asRelativePath(uri), line: diagnostic.range.start.line + 1,
    severity: SEVERITIES[diagnostic.severity] || "info", message: diagnostic.message,
    source: diagnostic.source ? String(diagnostic.source) : "",
  };
}

/** Editor context of a request: file, lines, selected text (or the lines of the diagnostic), diagnostics. */
function actionContext(document, range, diagnostics) {
  const start = range.start.line;
  const end = range.isEmpty ? range.end.line : (range.end.character === 0 && range.end.line > start ? range.end.line - 1 : range.end.line);
  const selection = range.isEmpty
    ? document.getText(new vscode.Range(Math.max(0, start - 3), 0, Math.min(document.lineCount - 1, end + 3), Number.MAX_SAFE_INTEGER))
    : document.getText(range);
  return {
    file: vscode.workspace.asRelativePath(document.uri), language: document.languageId, selection,
    startLine: range.isEmpty ? Math.max(1, start - 2) : start + 1, endLine: range.isEmpty ? Math.min(document.lineCount, end + 4) : end + 1,
    diagnostics: diagnostics.map((d) => diagnosticRow(document.uri, d)),
  };
}

class CarlEgidCodeActions {
  constructor(app) {
    this.app = app;
  }

  provideCodeActions(document, range, context) {
    if (document.uri.scheme !== "file") return [];
    const t = this.app.t;
    const actions = [];
    const diagnostics = (context.diagnostics || []).slice(0, MAX_FIX_ACTIONS);
    for (const diagnostic of diagnostics) {
      const action = new vscode.CodeAction(t("Ask CarlEgid to fix this"), KIND);
      action.diagnostics = [diagnostic];
      action.command = { command: "carlegid.fixDiagnostic", title: action.title,
        arguments: [document.uri, diagnostic.range, [diagnostic]] };
      actions.push(action);
      if (diagnostics.length > 1) action.title = `${t("Ask CarlEgid to fix this")}: ${diagnostic.message.slice(0, 60)}`;
    }
    if (!range.isEmpty) {
      for (const [kind, title] of SELECTION_ACTIONS) {
        const action = new vscode.CodeAction(t(title), REFACTOR_KIND);
        action.command = { command: `carlegid.selection.${kind}`, title: action.title, arguments: [document.uri, range] };
        actions.push(action);
      }
    }
    return actions;
  }
}

function register(app, sendRequest) {
  const provider = new CarlEgidCodeActions(app);
  const forSelection = (kind) => async (uri, range) => {
    const editor = vscode.window.activeTextEditor;
    const document = uri ? await vscode.workspace.openTextDocument(uri) : editor && editor.document;
    const chosen = range || (editor && editor.selection);
    if (!document || !chosen) return;
    if (chosen.isEmpty && kind !== "fix") {
      vscode.window.showInformationMessage(app.t("Select some code first."));
      return;
    }
    const diagnostics = vscode.languages.getDiagnostics(document.uri).filter((d) => d.range.intersection(chosen));
    await sendRequest(buildActionPrompt(kind, actionContext(document, chosen, diagnostics)));
  };
  return [
    vscode.languages.registerCodeActionsProvider({ scheme: "file" }, provider,
      { providedCodeActionKinds: [KIND, REFACTOR_KIND] }),
    ...SELECTION_ACTIONS.map(([kind]) => vscode.commands.registerCommand(`carlegid.selection.${kind}`, forSelection(kind))),
    vscode.commands.registerCommand("carlegid.fixDiagnostic", async (uri, range, diagnostics) => {
      const editor = vscode.window.activeTextEditor;
      const document = uri ? await vscode.workspace.openTextDocument(uri) : editor && editor.document;
      if (!document) return;
      const chosenRange = range || (editor ? editor.selection : new vscode.Range(0, 0, 0, 0));
      const chosen = diagnostics && diagnostics.length ? diagnostics
        : vscode.languages.getDiagnostics(document.uri).filter((d) => d.range.intersection(chosenRange));
      if (!chosen.length) {
        vscode.window.showInformationMessage(app.t("No problem reported here."));
        return;
      }
      // One line: an empty range (the lines around it are sent); several: every line of the problem, the last included
      const last = Math.min(chosenRange.end.line, Math.max(0, document.lineCount - 1));     // a stale range: clamped
      const lines = chosenRange.start.line >= last
        ? new vscode.Range(chosenRange.start.line, 0, chosenRange.start.line, 0)
        : new vscode.Range(chosenRange.start.line, 0, last, document.lineAt(last).text.length);
      await sendRequest(buildActionPrompt("fix", actionContext(document, lines, chosen)));
    }),
  ];
}

module.exports = { register, actionContext, SELECTION_ACTIONS };

/**
 * The tool rows of the chat are clickable, during the work and after it, and open a tab beside the chat:
 *
 *   Read / List ...        the file in the editor (at the line the call read from)
 *   Update / Write         a diff tab of THAT call: while it runs, the file now ↔ the text the tool is about to write
 *                          (lib/live_edits.proposedText, the change the permission is asked for); once applied, the
 *                          file before the call ↔ the file now (previousText); when the "before" cannot be rebuilt
 *                          (a whole-file write, or the file changed since) the review's diff of the turn
 *   Bash / Test / others   the full output of the call in a read-only tab
 *
 * The two sides of a diff are virtual documents (scheme carlegid-tool): nothing is written to disk.
 */

"use strict";

const fs = require("fs");
const path = require("path");
const vscode = require("vscode");
const live = require("../lib/live_edits");

const SCHEME = "carlegid-tool";
const FILE_TOOLS = new Set(["read_file", "list_directory", "list_files", "open_project"]);
const MAX_DOCUMENTS = 60;

class ToolTabs {
  constructor(app, hooks) {
    this.app = app;
    this.hooks = hooks;                  // {openFile(path, line), openDiff(path)}
    this.documents = new Map();          // uri path -> text
    this.sequence = 0;
    this.registration = vscode.workspace.registerTextDocumentContentProvider(SCHEME, {
      provideTextDocumentContent: (uri) => this.documents.get(uri.path) ?? "",
    });
  }

  absolute(target) {
    const text = String(target || "").trim();
    if (!text) return "";
    if (path.isAbsolute(text)) return path.resolve(text);
    const root = this.app.workspaceFolder();
    return root ? path.resolve(root, text) : "";
  }

  /** The editor's text when the file is open (unsaved edits included), else the disk; null when missing. */
  currentText(fsPath) {
    const open = (vscode.workspace.textDocuments || []).find((d) => d.uri.scheme === "file" && path.resolve(d.uri.fsPath) === fsPath);
    if (open) return open.getText();
    try {
      return fs.readFileSync(fsPath, "utf8");
    } catch (_) {
      return null;
    }
  }

  /** A virtual document with this text (its name ends like the file, so VS Code colours it with the right language). */
  virtual(name, text) {
    this.sequence += 1;
    const key = `/${this.sequence}/${name}`;
    this.documents.set(key, text);
    while (this.documents.size > MAX_DOCUMENTS) this.documents.delete(this.documents.keys().next().value);
    return vscode.Uri.from({ scheme: SCHEME, path: key });
  }

  async open(message) {
    const name = String(message.name || "");
    const args = message.args && typeof message.args === "object" ? message.args : {};
    if (live.EDIT_TOOLS.has(name)) return this.openEdit(name, args, message.state === "running");
    if (FILE_TOOLS.has(name) && typeof args.path === "string") {
      const line = Number(args.start_line || args.offset || args.line || 1) || 1;
      return this.hooks.openFile(this.absolute(args.path), line);
    }
    if (message.part === "in") return this.openText(`${name || "input"}-in.txt`, String(message.input || ""));
    return this.openOutput(name, args, String(message.output || ""));
  }

  async openEdit(name, args, running) {
    const fsPath = this.absolute(args.path);
    if (!fsPath) return undefined;
    const base = path.basename(fsPath);
    const current = this.currentText(fsPath);
    let before;
    let after;
    if (running) {
      before = current ?? "";
      after = live.proposedText(name, args, current === null ? undefined : current);
      if (after === null) after = current ?? "";
    } else {
      after = current ?? "";
      before = live.previousText(name, args, current);
      if (before === null) return this.hooks.openDiff(fsPath);        // the turn's restore point knows the original
    }
    const t = this.app.t;
    const title = running ? t("{name} (CarlEgid: now ↔ proposed)", { name: base }) : t("{name} (CarlEgid: before ↔ after)", { name: base });
    return vscode.commands.executeCommand("vscode.diff", this.virtual(base, before), this.virtual(base, after), title,
      { viewColumn: vscode.ViewColumn.Beside, preview: true, preserveFocus: false });
  }

  async openText(name, text) {
    const document = await vscode.workspace.openTextDocument(this.virtual(name, text));
    await vscode.window.showTextDocument(document, { viewColumn: vscode.ViewColumn.Beside, preview: true });
  }

  async openOutput(name, args, output) {
    const header = [args.command, args.query, args.pattern, args.target, args.url].filter((v) => typeof v === "string" && v).join("\n");
    const text = `${header ? `${header}\n\n` : ""}${output}`;
    const document = await vscode.workspace.openTextDocument(this.virtual(`${name || "output"}.log`, text));
    await vscode.window.showTextDocument(document, { viewColumn: vscode.ViewColumn.Beside, preview: true });
  }

  dispose() {
    this.registration.dispose();
    this.documents.clear();
  }
}

module.exports = { ToolTabs, SCHEME };

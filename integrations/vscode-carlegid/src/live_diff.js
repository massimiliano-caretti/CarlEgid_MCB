/**
 * Live diffs in the editor while CarlEgid writes.
 *
 * As soon as the engine streams a file-editing tool call (edit_file, multi_edit, write_file), the change it is about
 * to make is shown in the open editor of that file: the lines it replaces are struck through, the new lines appear
 * as ghost text with the whole change in the hover, and a CodeLens offers "Open live diff" (a diff editor
 * current ↔ proposed, updated live as further edits of the same file stream in). While the permission of the edit
 * is asked, this is what the user is deciding on. With `carlegid.liveDiff` = "diffEditor" the diff editor opens by
 * itself (beside, without taking the focus).
 *
 * When the tool has written the file the preview gives way to the review (src/review.js): per-hunk Accept / Reject,
 * and a diff editor whose right side is the real file, editable before accepting. A live diff editor that was open
 * for that file is replaced by the review diff.
 */

"use strict";

const fs = require("fs");
const path = require("path");
const vscode = require("vscode");
const live = require("../lib/live_edits");
const { settings } = require("./app");

const PROPOSED_SCHEME = "carlegid-proposed";
const GHOST_CHARS = 120;

class LiveDiffController {
  constructor(app, review) {
    this.app = app;
    this.review = review;
    this.pending = new Map();        // fsPath -> {callId, tool, args, proposed, hunks, opened} (the latest call on it)
    this.calls = new Map();          // call_id -> fsPath
    this.contentEmitter = new vscode.EventEmitter();
    this.lensEmitter = new vscode.EventEmitter();
    this.onDidChangeCodeLenses = this.lensEmitter.event;
    this.removedDecoration = vscode.window.createTextEditorDecorationType({
      isWholeLine: true,
      textDecoration: "line-through",
      backgroundColor: new vscode.ThemeColor("diffEditor.removedLineBackground"),
      overviewRulerColor: new vscode.ThemeColor("editorOverviewRuler.deletedForeground"),
      overviewRulerLane: vscode.OverviewRulerLane.Left,
    });
    this.addedDecoration = vscode.window.createTextEditorDecorationType({
      after: { color: new vscode.ThemeColor("editorGhostText.foreground"), fontStyle: "italic", margin: "0 0 0 1em" },
      overviewRulerColor: new vscode.ThemeColor("editorOverviewRuler.addedForeground"),
      overviewRulerLane: vscode.OverviewRulerLane.Left,
    });
    const self = this;
    this.disposables = [
      this.removedDecoration, this.addedDecoration,
      vscode.workspace.registerTextDocumentContentProvider(PROPOSED_SCHEME, {
        onDidChange: this.contentEmitter.event,
        provideTextDocumentContent(uri) {
          if (uri.query === "empty") return "";                 // left side of a file being created
          const entry = self.pending.get(vscode.Uri.file(uri.path).fsPath) || self.findByUriPath(uri.path);
          return entry ? entry.proposed : "";
        },
      }),
      vscode.languages.registerCodeLensProvider({ scheme: "file" }, this),
      vscode.window.onDidChangeVisibleTextEditors(() => this.decorate()),
      app.on("event", (event) => this.onEvent(event)),
      app.on("turnEnd", () => this.clearAll()),
      app.on("conversation", () => this.clearAll()),
    ];
  }

  get mode() {
    return settings().get("liveDiff") || "inline";
  }

  findByUriPath(uriPath) {
    for (const [fsPath, entry] of this.pending) if (vscode.Uri.file(fsPath).path === uriPath) return entry;
    return null;
  }

  absolute(target) {
    if (path.isAbsolute(target)) return path.resolve(target);
    const root = this.app.workspaceFolder();
    return root ? path.resolve(root, target) : "";
  }

  /**
   * Current text: the editor's text when the file is open (unsaved edits included), else the disk; null if missing.
   * `fromDisk`: right after the engine wrote the file (an open editor may not have reloaded it yet).
   */
  currentText(fsPath, fromDisk = false) {
    const open = fromDisk ? null
      : (vscode.workspace.textDocuments || []).find((d) => d.uri.scheme === "file" && path.resolve(d.uri.fsPath) === fsPath);
    if (open) return open.getText();
    try {
      return fs.readFileSync(fsPath, "utf8");
    } catch (_) {
      return null;
    }
  }

  onEvent(event) {
    if (!event || this.mode === "off") return;
    if (event.type === "tool_call" && live.EDIT_TOOLS.has(event.name)) {
      this.preview(event.call_id, event.name, event.arguments || {});
    } else if (event.type === "tool_result" && this.calls.has(event.call_id)) {
      const fsPath = this.calls.get(event.call_id);
      this.calls.delete(event.call_id);
      this.settle(fsPath, event.call_id, Boolean(event.ok)).catch(() => { /* the review shows the change anyway */ });
    }
  }

  preview(callId, tool, args) {
    const fsPath = args && typeof args.path === "string" ? this.absolute(args.path.trim()) : "";
    if (!fsPath) return;
    const result = live.preview(tool, args, this.currentText(fsPath));
    if (!result) return;
    const previous = this.pending.get(fsPath);
    this.pending.set(fsPath, { callId, tool, args, proposed: result.proposed, hunks: result.hunks, opened: Boolean(previous && previous.opened) });
    if (callId) this.calls.set(callId, fsPath);
    this.contentEmitter.fire(this.proposedUri(fsPath));
    this.lensEmitter.fire();
    this.decorate();
    if (this.mode === "diffEditor" && !(previous && previous.opened)) this.openLiveDiff(fsPath, true);
  }

  /**
   * The tool finished: the review takes over (written) or the preview disappears (failed / denied). When a later
   * call on the same file is still waiting (several edits in one answer), its preview stays: recomputed on the text
   * just written, or dropped when it no longer applies.
   */
  async settle(fsPath, callId, written) {
    const entry = this.pending.get(fsPath);
    if (entry && callId && entry.callId && entry.callId !== callId) {
      if (!written) return;
      const result = live.preview(entry.tool, entry.args, this.currentText(fsPath, true));
      if (result) {
        Object.assign(entry, { proposed: result.proposed, hunks: result.hunks });
        this.contentEmitter.fire(this.proposedUri(fsPath));
      } else {
        this.pending.delete(fsPath);
        this.calls.delete(entry.callId);
      }
      this.lensEmitter.fire();
      this.decorate();
      return;
    }
    this.pending.delete(fsPath);
    this.lensEmitter.fire();
    this.decorate();
    if (!entry) return;
    if (written && entry.opened && this.review) {
      await this.review.refresh();
      await this.review.openDiff(fsPath);                 // right side = the real file: editable before Accept
    }
  }

  clearAll() {
    if (!this.pending.size) return;
    this.pending.clear();
    this.calls.clear();
    this.lensEmitter.fire();
    this.decorate();
  }

  proposedUri(fsPath) {
    return vscode.Uri.file(fsPath).with({ scheme: PROPOSED_SCHEME });
  }

  async openLiveDiff(target, preserveFocus = false) {
    const fsPath = target instanceof vscode.Uri ? target.fsPath
      : target ? this.absolute(String(target)) : (vscode.window.activeTextEditor ? vscode.window.activeTextEditor.document.uri.fsPath : "");
    const entry = this.pending.get(fsPath);
    if (!entry) {
      vscode.window.showInformationMessage(this.app.t("CarlEgid is not changing this file right now."));
      return;
    }
    entry.opened = true;
    const left = fs.existsSync(fsPath) ? vscode.Uri.file(fsPath) : this.proposedUri(fsPath).with({ query: "empty" });
    const title = this.app.t("{name} (CarlEgid: now ↔ being written)", { name: path.basename(fsPath) });
    await vscode.commands.executeCommand("vscode.diff", left, this.proposedUri(fsPath), title,
      { preview: true, preserveFocus, viewColumn: vscode.ViewColumn.Active });
  }

  // ------------------------------------------------------------------ editor chrome
  provideCodeLenses(document) {
    const entry = this.pending.get(path.resolve(document.uri.fsPath));
    if (!entry || !entry.hunks.length) return [];
    const t = this.app.t;
    const first = Math.min(Math.max(0, entry.hunks[0].old_start - 1), Math.max(0, document.lineCount - 1));
    const where = new vscode.Range(first, 0, first, 0);
    return [
      new vscode.CodeLens(where, { title: `$(loading~spin) ${t("CarlEgid is writing: {count} changes", { count: entry.hunks.length })}`, command: "" }),
      new vscode.CodeLens(where, { title: t("Open live diff"), command: "carlegid.liveDiff.open", arguments: [document.uri] }),
    ];
  }

  decorate() {
    for (const editor of vscode.window.visibleTextEditors || []) {
      const document = editor.document;
      const entry = document.uri.scheme === "file" ? this.pending.get(path.resolve(document.uri.fsPath)) : null;
      const removed = [];
      const added = [];
      const last = Math.max(0, document.lineCount - 1);
      for (const marker of entry ? live.markers(entry.hunks) : []) {
        const hover = new vscode.MarkdownString().appendCodeblock(
          [...marker.removed.map((l) => `- ${l}`), ...marker.added.map((l) => `+ ${l}`)].join("\n"), "diff");
        if (marker.removedLines) {
          removed.push({ range: new vscode.Range(Math.min(marker.line, last), 0, Math.min(marker.line + marker.removedLines - 1, last), 0), hoverMessage: hover });
        }
        if (marker.added.length) {
          // Ghost text after the line the new lines follow (the first one, and how many more)
          const anchor = Math.min(marker.removedLines ? marker.line + marker.removedLines - 1 : Math.max(0, marker.line - 1), last);
          const firstLine = marker.added[0].trim().slice(0, GHOST_CHARS);
          const more = marker.added.length > 1 ? `  (+${marker.added.length - 1})` : "";
          added.push({ range: new vscode.Range(anchor, Number.MAX_SAFE_INTEGER, anchor, Number.MAX_SAFE_INTEGER), hoverMessage: hover,
            renderOptions: { after: { contentText: `⟶ ${firstLine}${more}` } } });
        }
      }
      editor.setDecorations(this.removedDecoration, removed);
      editor.setDecorations(this.addedDecoration, added);
    }
  }

  dispose() {
    for (const disposable of [...this.disposables, this.contentEmitter, this.lensEmitter]) disposable.dispose();
  }
}

module.exports = { LiveDiffController, PROPOSED_SCHEME };

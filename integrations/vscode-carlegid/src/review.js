/**
 * Review of the files CarlEgid changed in the workspace ("CarlEgid Changes" view, diff editor, CodeLens).
 *
 *  - the view lists the files of the latest turn that changed files, each with its hunks;
 *  - a file opens in VS Code's diff editor: original (from the turn's restore point) ↔ the file now;
 *  - every hunk can be accepted or rejected (view buttons, or the CodeLens above the hunk in the editor);
 *    rejecting restores that part of the original from the restore point and the engine tells the agent at its
 *    next turn; Accept all / Reject all / Undo the whole turn act on every file;
 *  - "Keep with a note" (CodeLens) accepts a hunk with a comment of the user ("keep this, but rename X"): the change
 *    stays and the engine hands the comment to the agent at its next turn (engines with the "hunk_notes" feature);
 *  - pending hunks are highlighted in the editors and counted in the status bar.
 *
 * Engine endpoints: /api/editor/changes/... (engine/api/routes/files/editor.py). An older engine without them still gets
 * the restore points with "Undo" (POST /api/conversations/{chat}/checkpoints/{id}/restore).
 */

"use strict";

const path = require("path");
const vscode = require("vscode");
const hunks = require("../lib/hunks");

const ORIGINAL_SCHEME = "carlegid-original";

class ReviewController {
  constructor(app, status) {
    this.app = app;
    this.status = status;
    this.data = null;               // GET /api/editor/changes result
    this.legacyPoints = null;       // older engines: restore points only
    this.error = "";
    this.originals = new Map();     // fsPath -> original text (diff editor)
    this.hunkNotes = false;         // the engine accepts a note with an accepted hunk
    this.changeEmitter = new vscode.EventEmitter();
    this.onDidChangeTreeData = this.changeEmitter.event;
    this.lensEmitter = new vscode.EventEmitter();
    this.onDidChangeCodeLenses = this.lensEmitter.event;
    this.contentEmitter = new vscode.EventEmitter();
    this.addedDecoration = vscode.window.createTextEditorDecorationType({
      isWholeLine: true,
      backgroundColor: new vscode.ThemeColor("diffEditor.insertedLineBackground"),
      overviewRulerColor: new vscode.ThemeColor("editorOverviewRuler.addedForeground"),
      overviewRulerLane: vscode.OverviewRulerLane.Left,
    });
    this.removedDecoration = vscode.window.createTextEditorDecorationType({
      isWholeLine: true,
      borderStyle: "solid",
      borderWidth: "2px 0 0 0",
      borderColor: new vscode.ThemeColor("editorOverviewRuler.deletedForeground"),
      overviewRulerColor: new vscode.ThemeColor("editorOverviewRuler.deletedForeground"),
      overviewRulerLane: vscode.OverviewRulerLane.Left,
    });
    this.tree = vscode.window.createTreeView("carlegid.review", { treeDataProvider: this, showCollapseAll: true });
    const self = this;
    this.disposables = [
      this.tree, this.addedDecoration, this.removedDecoration,
      vscode.workspace.registerTextDocumentContentProvider(ORIGINAL_SCHEME, {
        onDidChange: this.contentEmitter.event,
        provideTextDocumentContent(uri) {
          if (uri.query === "empty") return "";                 // right side of a deleted file
          return self.originals.get(uri.path) ?? "";
        },
      }),
      vscode.languages.registerCodeLensProvider({ scheme: "file" }, this),
      vscode.window.onDidChangeVisibleTextEditors(() => this.decorate()),
      vscode.workspace.onDidSaveTextDocument((document) => {
        if (this.fileFor(document.uri.fsPath)) this.refresh();
      }),
      app.on("turnEnd", () => this.refresh()),
      app.on("conversation", () => this.refresh()),
      app.on("event", (event) => {
        if (event.type === "tool_result" && event.ok && /^(edit_file|multi_edit|write_file|refactor|undo_changes)/.test(event.name || "")) {
          this.scheduleRefresh();
        }
      }),
    ];
    this.refreshTimer = null;
    this.refreshSeq = 0;            // only the latest refresh applies its answer (turnEnd and tool events overlap)
  }

  // ------------------------------------------------------------------ data
  scheduleRefresh() {
    clearTimeout(this.refreshTimer);
    this.refreshTimer = setTimeout(() => this.refresh(), 700);
  }

  async refresh() {
    const conversationId = this.app.conversationId;
    const seq = ++this.refreshSeq;
    const stale = () => seq !== this.refreshSeq || this.app.conversationId !== conversationId;
    this.error = "";
    if (!conversationId) {
      this.data = null;
      this.legacyPoints = null;
    } else {
      let changes = false;
      try {
        changes = await this.app.client.has("changes");
        const result = await this.app.client.request(changes
          ? `/api/editor/changes/${conversationId}` : `/api/conversations/${conversationId}/checkpoints`);
        // Another chat or a newer refresh meanwhile: its own answer is the one to show
        if (stale()) return;
        this.data = changes ? result : null;
        this.legacyPoints = changes ? null : result;
        this.hunkNotes = changes && await this.app.client.has("hunk_notes");
      } catch (error) {
        if (stale()) return;
        if (!changes) this.data = null;
        this.error = error.message;
        if (error.status === 404) { this.data = null; this.legacyPoints = null; }
      }
    }
    this.originals.clear();
    for (const file of (this.data && this.data.files) || []) {
      this.originals.set(vscode.Uri.file(file.path).path, file.original || "");
      this.contentEmitter.fire(this.originalUri(file.path));
    }
    this.updateChrome();
    this.changeEmitter.fire();
    this.lensEmitter.fire();
    this.decorate();
    this.app.emit("refreshed", { kind: "review" });
  }

  get pending() {
    return (this.data && this.data.pending) || 0;
  }

  updateChrome() {
    const t = this.app.t;
    const pending = this.pending;
    this.status.setPendingHunks(pending);
    this.tree.badge = pending ? { value: pending, tooltip: t("{count} changes waiting for your review", { count: pending }) } : undefined;
    const point = this.data && this.data.checkpoint;
    if (this.error) this.tree.message = this.error;
    else if (point) this.tree.message = t("Turn #{id}: {label}", { id: point.id, label: String(point.label || "").slice(0, 60) });
    else this.tree.message = undefined;
    vscode.commands.executeCommand("setContext", "carlegid.hasChanges", Boolean(point));
    vscode.commands.executeCommand("setContext", "carlegid.pendingHunks", pending);
  }

  fileFor(fsPath) {
    const files = (this.data && this.data.files) || [];
    const wanted = path.resolve(String(fsPath || ""));
    return files.find((file) => path.resolve(file.path) === wanted || file.relative === fsPath) || null;
  }

  originalUri(fsPath) {
    return vscode.Uri.file(fsPath).with({ scheme: ORIGINAL_SCHEME });
  }

  // ------------------------------------------------------------------ tree
  getTreeItem(element) {
    return element.item;
  }

  getChildren(element) {
    const t = this.app.t;
    if (element) return element.children || [];
    if (!this.app.conversationId) return [this.messageNode(t("No CarlEgid chat in this workspace yet."))];
    if (this.legacyPoints) {
      if (!this.legacyPoints.length) return [this.messageNode(t("No file changes to review."))];
      return this.legacyPoints.map((point) => {
        const item = new vscode.TreeItem(`#${point.id} ${point.label || ""}`, vscode.TreeItemCollapsibleState.None);
        item.description = t("{count} files", { count: (point.files || []).length });
        item.contextValue = "carlegid.point";
        item.tooltip = (point.files || []).join("\n");
        item.iconPath = new vscode.ThemeIcon("history");
        return { item, point };
      });
    }
    const files = ((this.data && this.data.files) || []).filter((file) => file.status !== "unchanged");
    if (!files.length) return [this.messageNode(this.error || t("No file changes to review."))];
    return files.map((file) => this.fileNode(file));
  }

  messageNode(text) {
    const item = new vscode.TreeItem(text, vscode.TreeItemCollapsibleState.None);
    item.contextValue = "carlegid.message";
    return { item };
  }

  fileNode(file) {
    const t = this.app.t;
    const uri = vscode.Uri.file(file.path);
    const item = new vscode.TreeItem(uri, file.too_large ? vscode.TreeItemCollapsibleState.None : vscode.TreeItemCollapsibleState.Expanded);
    item.label = path.basename(file.path);
    const folder = path.dirname(file.relative || file.path);
    const statusText = { added: t("new"), deleted: t("deleted") }[file.status] || "";
    item.description = [folder === "." ? "" : folder, `+${file.added} −${file.removed}`, statusText,
      file.pending ? t("{count} to review", { count: file.pending }) : t("reviewed")].filter(Boolean).join("  ");
    item.contextValue = `carlegid.file${file.pending ? ".pending" : ""}`;
    item.tooltip = file.too_large ? t("File too large for the review: use Undo") : file.relative || file.path;
    item.command = { command: "carlegid.review.openDiff", title: t("Open diff"), arguments: [file.path] };
    const node = { item, file };
    node.children = (file.hunks || []).map((hunk) => this.hunkNode(file, hunk));
    return node;
  }

  hunkNode(file, hunk) {
    const t = this.app.t;
    const item = new vscode.TreeItem(hunks.hunkHeader(hunk), vscode.TreeItemCollapsibleState.None);
    item.description = hunks.hunkPreview(hunk);
    const accepted = hunk.status === "accepted";
    item.contextValue = accepted ? "carlegid.hunk.accepted" : "carlegid.hunk.pending";
    item.iconPath = new vscode.ThemeIcon(accepted ? "pass" : hunk.new_lines && hunk.old_lines ? "diff-modified"
      : hunk.new_lines ? "diff-added" : "diff-removed");
    const removed = (hunk.removed || []).slice(0, 12).map((line) => `- ${line.replace(/\r?\n$/, "")}`);
    const added = (hunk.added || []).slice(0, 12).map((line) => `+ ${line.replace(/\r?\n$/, "")}`);
    item.tooltip = new vscode.MarkdownString().appendCodeblock([...removed, ...added].join("\n"), "diff");
    item.command = { command: "carlegid.review.openDiff", title: t("Open diff"), arguments: [file.path, hunk.id] };
    return { item, file, hunk };
  }

  // ------------------------------------------------------------------ CodeLens and decorations
  provideCodeLenses(document) {
    const file = this.fileFor(document.uri.fsPath);
    if (!file || !(file.hunks || []).length) return [];
    const t = this.app.t;
    const lenses = [];
    for (const hunk of file.hunks) {
      if (hunk.status === "accepted") continue;
      const range = hunks.currentRange(hunk);
      const line = Math.min(range.start, Math.max(0, document.lineCount - 1));
      const where = new vscode.Range(line, 0, line, 0);
      lenses.push(
        new vscode.CodeLens(where, { title: `$(check) ${t("Accept")}`, command: "carlegid.review.acceptHunk", arguments: [file.path, hunk.id] }),
        new vscode.CodeLens(where, { title: `$(discard) ${t("Reject")}`, command: "carlegid.review.rejectHunk", arguments: [file.path, hunk.id] }),
        ...(this.hunkNotes ? [new vscode.CodeLens(where, { title: `$(comment) ${t("Keep with a note")}`, command: "carlegid.review.acceptHunk", arguments: [file.path, hunk.id, { note: true }] })] : []),
        new vscode.CodeLens(where, { title: t("CarlEgid change {header}", { header: hunks.hunkHeader(hunk) }), command: "carlegid.review.openDiff", arguments: [file.path, hunk.id] }),
      );
    }
    return lenses;
  }

  decorate() {
    for (const editor of vscode.window.visibleTextEditors) {
      const file = editor.document.uri.scheme === "file" ? this.fileFor(editor.document.uri.fsPath) : null;
      const added = [];
      const removed = [];
      for (const hunk of (file && file.hunks) || []) {
        if (hunk.status === "accepted") continue;
        const range = hunks.currentRange(hunk);
        const last = Math.max(0, editor.document.lineCount - 1);
        if (range.deletion) removed.push(new vscode.Range(Math.min(range.start, last), 0, Math.min(range.start, last), 0));
        else added.push(new vscode.Range(Math.min(range.start, last), 0, Math.min(range.end, last), 0));
      }
      editor.setDecorations(this.addedDecoration, added);
      editor.setDecorations(this.removedDecoration, removed);
    }
  }

  // ------------------------------------------------------------------ actions
  resolveTarget(target, hunkId) {
    if (target && target.file) return { file: target.file, hunk: target.hunk || null };
    const fsPath = target instanceof vscode.Uri ? target.fsPath : target;
    const file = this.fileFor(fsPath || (vscode.window.activeTextEditor && vscode.window.activeTextEditor.document.uri.fsPath));
    const hunk = file && hunkId ? (file.hunks || []).find((h) => h.id === hunkId) || null : null;
    return { file, hunk };
  }

  async openDiff(target, hunkId) {
    const t = this.app.t;
    if (!this.data) await this.refresh();
    const { file, hunk } = this.resolveTarget(target, hunkId);
    if (!file) {
      vscode.window.showInformationMessage(t("This file was not changed by CarlEgid's latest turn."));
      return;
    }
    this.originals.set(vscode.Uri.file(file.path).path, file.original || "");
    const left = this.originalUri(file.path);
    const right = file.status === "deleted" ? left.with({ query: "empty" }) : vscode.Uri.file(file.path);
    const title = t("{name} (CarlEgid: before ↔ now)", { name: path.basename(file.path) });
    const options = {};
    if (hunk) {
      const range = hunks.currentRange(hunk);
      options.selection = new vscode.Range(range.start, 0, range.start, 0);
    }
    await vscode.commands.executeCommand("vscode.diff", left, right, title, options);
  }

  async ready(file) {
    const t = this.app.t;
    if (this.app.busy) {
      vscode.window.showWarningMessage(t("Wait for CarlEgid to finish answering"));
      return false;
    }
    const document = vscode.workspace.textDocuments.find((d) => d.uri.scheme === "file" && path.resolve(d.uri.fsPath) === path.resolve(file.path));
    if (document && document.isDirty) {
      const save = t("Save and continue");
      const choice = await vscode.window.showWarningMessage(t("{name} has unsaved changes.", { name: path.basename(file.path) }), { modal: true }, save);
      if (choice !== save) return false;
      await document.save();
      await this.refresh();
    }
    return true;
  }

  async post(action, body) {
    const conversationId = this.app.conversationId;
    try {
      return await this.app.client.request(`/api/editor/changes/${conversationId}/${action}`, { method: "POST", body });
    } catch (error) {
      vscode.window.showErrorMessage(this.app.t("CarlEgid: {error}", { error: this.app.t(error.message) }));
      return null;
    } finally {
      await this.refresh();
    }
  }

  checkpoint() {
    return this.data && this.data.checkpoint ? this.data.checkpoint.id : null;
  }

  /** Accept a hunk; with { note: true } the user writes a comment that reaches the agent at its next turn. */
  async acceptHunk(target, hunkId, options) {
    const { file, hunk } = this.resolveTarget(target, hunkId);
    if (!file || !hunk) return;
    const body = { path: file.path, hunk_ids: [hunk.id], checkpoint: this.checkpoint() };
    if (options && options.note) {
      const t = this.app.t;
      const note = await vscode.window.showInputBox({
        title: t("Keep this change with a note"),
        prompt: t("Your note for CarlEgid (e.g. keep this, but rename X)"),
        ignoreFocusOut: true,
      });
      if (!note || !note.trim()) return;                      // cancelled: nothing accepted
      body.note = note.trim();
    }
    const result = await this.post("accept", body);
    if (result && result.noted) vscode.window.showInformationMessage(this.app.t("CarlEgid reads your note at its next turn"));
  }

  async rejectHunk(target, hunkId) {
    const { file, hunk } = this.resolveTarget(target, hunkId);
    if (!file || !hunk || !(await this.ready(file))) return;
    const fresh = this.fileFor(file.path);
    const current = fresh && (fresh.hunks || []).find((h) => h.id === hunk.id);
    if (!current) return;
    await this.post("reject", { path: file.path, hunk_id: current.id, hunk: current, checkpoint: this.checkpoint() });
  }

  async acceptFile(target) {
    const { file } = this.resolveTarget(target);
    if (file) await this.post("accept", { path: file.path, checkpoint: this.checkpoint() });
  }

  async rejectFile(target) {
    const t = this.app.t;
    const { file } = this.resolveTarget(target);
    if (!file || !(await this.ready(file))) return;
    const yes = t("Reject the file");
    const message = file.status === "added"
      ? t("Delete {name}, created by CarlEgid?", { name: path.basename(file.path) })
      : t("Put {name} back as it was before CarlEgid's turn?", { name: path.basename(file.path) });
    if (await vscode.window.showWarningMessage(message, { modal: true }, yes) !== yes) return;
    await this.post("reject", { path: file.path, checkpoint: this.checkpoint() });
  }

  async acceptAll() {
    if (this.data && this.data.checkpoint) await this.post("accept", { checkpoint: this.checkpoint() });
  }

  async rejectAll() {
    const t = this.app.t;
    if (!this.data || !this.data.checkpoint) return;
    for (const file of this.data.files || []) {
      if (!(await this.ready(file))) return;
    }
    const yes = t("Reject all");
    if (await vscode.window.showWarningMessage(t("Put every file of this turn back as it was before?"), { modal: true }, yes) !== yes) return;
    await this.post("reject", { checkpoint: this.checkpoint() });
  }

  /** The whole turn (restore point) undone: also later turns' changes, as the Undo button of the web interface. */
  async undoTurn(checkpointArg) {
    const t = this.app.t;
    const conversationId = this.app.conversationId;
    let checkpoint = checkpointArg && checkpointArg.point ? checkpointArg.point.id : Number(checkpointArg) || this.checkpoint();
    if (!checkpoint && this.legacyPoints && this.legacyPoints.length) checkpoint = this.legacyPoints[0].id;
    if (!conversationId || !checkpoint) {
      vscode.window.showInformationMessage(t("No file changes to review."));
      return;
    }
    if (this.app.busy) {
      vscode.window.showWarningMessage(t("Wait for CarlEgid to finish answering"));
      return;
    }
    const yes = t("Undo the turn");
    const answer = await vscode.window.showWarningMessage(
      t("Undo every file change of turn #{id} (and of the turns after it)?", { id: checkpoint }), { modal: true }, yes);
    if (answer !== yes) return;
    try {
      const result = await this.app.client.has("undo_turn")
        ? await this.app.client.request(`/api/editor/changes/${conversationId}/undo`, { method: "POST", body: { checkpoint } })
        : await this.app.client.request(`/api/conversations/${conversationId}/checkpoints/${checkpoint}/restore`, { method: "POST" });
      vscode.window.showInformationMessage(t("{count} files restored", { count: ((result && result.restored) || []).length }));
    } catch (error) {
      vscode.window.showErrorMessage(t("CarlEgid: {error}", { error: t(error.message) }));
    }
    await this.refresh();
  }

  dispose() {
    clearTimeout(this.refreshTimer);
    for (const disposable of [...this.disposables, this.changeEmitter, this.lensEmitter, this.contentEmitter]) disposable.dispose();
  }
}

module.exports = { ReviewController, ORIGINAL_SCHEME };

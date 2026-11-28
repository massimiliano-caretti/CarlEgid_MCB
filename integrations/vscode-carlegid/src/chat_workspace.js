/**
 * Where the panel's chat works (engine/api/routes/chat/workspace.py, owner only; the web interface's counterpart is
 * interface/js/components/chat_workspace.js):
 *
 *   "/add-dir [path]"  extra working folders of the chat: with a path it is added at once; alone, the chat's folders
 *                      are listed (remove one: the folder itself is not touched) with "Add a folder..." (VS Code's
 *                      folder picker). The engine applies the same checks as opening a project, and inside a turn
 *                      the same permission rules as the open project (engine/coding/workspace/added_folders.py)
 *   "/worktree"        run the chat in an isolated git worktree (engine/coding/workspace/chat_worktree.py): start, see the
 *                      files changed in the copy (a click opens the diff against the project), merge them into the
 *                      project or discard the copy. Merge and discard are asked first in a modal dialog listing the
 *                      files; a discarded copy goes to the trash, the project folder is never touched by a discard.
 */

"use strict";

const path = require("path");
const fs = require("fs");
const vscode = require("vscode");

/** The label of a change in the worktree (pure). */
function changeStatusText(status, t) {
  if (status === "added") return t("added");
  if (status === "modified") return t("modified");
  if (status === "deleted") return t("deleted");
  return String(status || "");
}

/** The list of the changed files shown in the merge confirmation (pure). */
function changedFilesText(state, t) {
  const lines = ((state && state.changes) || []).map((change) => `${changeStatusText(change.status, t)}: ${change.path}`);
  return lines.length ? lines.join("\n") : t("No file changed in the worktree yet");
}

/** `relative` resolved inside `folder`, or null when it would leave it ("../x", an absolute path) (pure). */
function insideFolder(folder, relative) {
  if (!folder || !relative) return null;
  const root = path.resolve(String(folder));
  const target = path.resolve(root, String(relative));
  const rest = path.relative(root, target);
  return rest && rest.split(path.sep)[0] !== ".." && !path.isAbsolute(rest) ? target : null;
}

class ChatWorkspace {
  /** @param {object} app the extension's app (client, conversationId, workspaceFolder, t) */
  constructor(app) {
    this.app = app;
  }

  get t() {
    return this.app.t;
  }

  fail(error) {
    vscode.window.showWarningMessage((error && error.message) || String(error));
  }

  // ------------------------------------------------------------------ added folders
  async addDir(conversationId, value) {
    const t = this.t;
    const base = `/api/conversations/${conversationId}/folders`;
    if (value) {
      try {
        await this.app.client.request(base, { method: "POST", body: { path: value } });
        vscode.window.showInformationMessage(t("Folder added to the chat"));
        return true;
      } catch (error) {
        this.fail(error);
        return false;
      }
    }
    let state;
    try { state = await this.app.client.request(base); } catch (error) { this.fail(error); return false; }
    const add = { label: `$(add) ${t("Add a folder...")}`, add: true };
    const items = [add, ...((state && state.folders) || []).map((folder) => ({
      label: `$(close) ${folder}`, detail: t("Remove from the chat (the folder is not touched)"), folder,
    }))];
    const placeHolder = state && state.main ? `${t("Open project:")} ${state.main}` : t("No project open");
    const choice = await vscode.window.showQuickPick(items, { placeHolder, title: t("Folders of the chat") });
    if (!choice) return false;
    if (choice.folder) {
      try {
        await this.app.client.request(`${base}?path=${encodeURIComponent(choice.folder)}`, { method: "DELETE" });
        vscode.window.showInformationMessage(t("Folder removed from the chat (the folder is not touched): {folder}", { folder: choice.folder }));
        return true;
      } catch (error) {
        this.fail(error);
        return false;
      }
    }
    const root = this.app.workspaceFolder ? this.app.workspaceFolder() : "";
    const picked = await vscode.window.showOpenDialog({ canSelectFolders: true, canSelectFiles: false, canSelectMany: false,
      openLabel: t("Add to the chat"), title: t("Add a working folder to this chat (same rules as the project)"),
      defaultUri: root ? vscode.Uri.file(path.dirname(root)) : undefined });
    if (!picked || !picked.length) return false;
    return this.addDir(conversationId, picked[0].fsPath);
  }

  // ------------------------------------------------------------------ isolated worktree
  async worktree(conversationId) {
    const t = this.t;
    const base = `/api/conversations/${conversationId}/worktree`;
    let state;
    try { state = await this.app.client.request(base); } catch (error) { this.fail(error); return undefined; }
    state = state || {};                                         // an engine answering 204: no worktree
    if (!state.active) {
      if (!state.main) {
        vscode.window.showWarningMessage(t("Open a code folder in this chat first"));
        return undefined;
      }
      const start = t("Start");
      const choice = await vscode.window.showInformationMessage(t("Isolated worktree"), { modal: true,
        detail: t("Run this chat in an isolated copy of the project (a git worktree on a new branch). Your folder is not touched until you merge; you can discard the copy at the end.") }, start);
      if (choice !== start) return undefined;
      try {
        await this.app.client.request(base, { method: "POST" });
        vscode.window.showInformationMessage(t("The chat now works in an isolated worktree"));
        return "started";
      } catch (error) {
        this.fail(error);
        return undefined;
      }
    }
    const count = state.change_count || 0;
    const actions = [];
    if (count) {
      actions.push({ label: `$(git-merge) ${t("Merge")}`, action: "merge" },
        { label: `$(git-merge) ${t("Merge and close")}`, action: "mergeClose" });
    }
    actions.push({ label: `$(trash) ${t("Discard")}`, action: "discard" });
    const files = (state.changes || []).map((change) => ({
      label: change.path, description: changeStatusText(change.status, t), change,
    }));
    const separator = (label) => ({ label, kind: vscode.QuickPickItemKind ? vscode.QuickPickItemKind.Separator : -1 });
    const choice = await vscode.window.showQuickPick(
      [...actions, separator(t("Files changed ({count})", { count })), ...files],
      { title: `${t("Worktree:")} ${state.path}${state.branch ? ` (${state.branch})` : ""}`, placeHolder: `${t("Project:")} ${state.source}` });
    if (!choice) return undefined;
    if (choice.change) return this.openChange(state, choice.change);
    if (choice.action === "discard") return this.discard(base, state);
    return this.merge(base, state, choice.action === "mergeClose");
  }

  /** A changed file of the worktree against the same file in the project (or the one side that exists). */
  async openChange(state, change) {
    const copy = insideFolder(state.path, change.path);
    const original = insideFolder(state.source, change.path);
    if (!copy || !original) return undefined;                  // a path leaving the two folders is never opened
    if (fs.existsSync(copy) && fs.existsSync(original)) {
      return vscode.commands.executeCommand("vscode.diff", vscode.Uri.file(original), vscode.Uri.file(copy),
        `${path.basename(change.path)} (${this.t("Project:")} ↔ ${this.t("Worktree:")})`, { preview: true });
    }
    const existing = fs.existsSync(copy) ? copy : original;
    return vscode.commands.executeCommand("vscode.open", vscode.Uri.file(existing), { preview: true });
  }

  async merge(base, state, close) {
    const t = this.t;
    const confirm = t("Merge");
    const answer = await vscode.window.showWarningMessage(t("Merge into the project"), { modal: true,
      detail: t("These files will be written into {folder} (a restore point is made; files you changed there meanwhile stop the merge):\n\n{files}",
        { folder: state.source, files: changedFilesText(state, t) }) }, confirm);
    if (answer !== confirm) return undefined;
    try {
      const result = await this.app.client.request(`${base}/merge`, { method: "POST", body: { confirm: true, close } });
      vscode.window.showInformationMessage(t("{count} files merged", { count: ((result && result.written) || []).length }));
      if (result && result.branch_kept) vscode.window.showInformationMessage(t("Branch kept (it has commits): {branch}", { branch: result.branch_kept }));
      return result;
    } catch (error) {
      this.fail(error);
      return undefined;
    }
  }

  async discard(base, state) {
    const t = this.t;
    const confirm = t("Discard");
    const answer = await vscode.window.showWarningMessage(t("Discard the worktree"), { modal: true,
      detail: t("The worktree and its {count} changed files go to the trash (restorable); your project folder is not touched.",
        { count: state.change_count || 0 }) }, confirm);
    if (answer !== confirm) return undefined;
    try {
      const result = await this.app.client.request(`${base}/discard`, { method: "POST", body: { confirm: true } });
      vscode.window.showInformationMessage(t("Worktree discarded"));
      if (result && result.branch_kept) vscode.window.showInformationMessage(t("Branch kept (it has commits): {branch}", { branch: result.branch_kept }));
      return result;
    } catch (error) {
      this.fail(error);
      return undefined;
    }
  }
}

module.exports = { ChatWorkspace, changeStatusText, changedFilesText, insideFolder };

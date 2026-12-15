/**
 * Jump to the next edit (carlegid.completion.nextEdit, off by default), beside the inline completion: after a
 * signature changes, the callers it left behind are the next places to update. The engine finds them
 * (POST /api/editor/next-edit: the coding agent's signature watch, compared with the last commit); here:
 *
 *  - nothing runs while the setting is off: no listener, no request, the inline completion's keystrokes untouched;
 *  - on: a change only marks results stale and restarts an idle timer (no text read on a keystroke); after
 *    LIMITS.idleMs without changes the documents are asked, one request at a time, and the next change aborts the
 *    request in flight; a result is kept per document version (asked once per version) and dropped when its document
 *    or a file it points into changes or is saved;
 *  - the status bar item beside "Tab" shows how many places are left; the item, or "CarlEgid: Jump to the next place
 *    to update" (Ctrl+Alt+J while some are known), opens the next one, the certain callers first.
 */

"use strict";

const vscode = require("vscode");
const N = require("../lib/next_edit");
const { settings } = require("./app");

const CONTEXT_KEY = "carlegid.nextEditAvailable";

class NextEditController {
  constructor(app) {
    this.app = app;
    this.results = new N.NextEditResults();
    this.pending = new Map();          // uri -> document, asked after the next idle pause
    this.timer = null;
    this.dueAt = 0;                    // the idle timer fires the lookups at this time (moved by every keystroke)
    this.controller = null;            // AbortController of the requests in flight (the next change aborts them)
    this.running = null;               // the flush in progress
    this.listeners = [];               // only while the setting is on
    this.item = null;
    this.shown = false;                // the context key as last set
    this.disposables = [
      vscode.commands.registerCommand("carlegid.nextEdit", () => this.jump()),
      vscode.workspace.onDidChangeConfiguration((event) => {
        if (event.affectsConfiguration("carlegid.completion.nextEdit")) this.sync();
      }),
    ];
    this.sync();
  }

  get enabled() {
    return settings().get("completion.nextEdit") === true;
  }

  sync() {
    if (this.enabled && !this.listeners.length) this.start();
    else if (!this.enabled && this.listeners.length) this.stop();
  }

  start() {
    this.item = vscode.window.createStatusBarItem("carlegid.nextEdit", vscode.StatusBarAlignment.Right, 98.5);
    this.item.name = this.app.t("CarlEgid next edit");
    this.item.command = "carlegid.nextEdit";
    this.listeners = [
      this.item,
      vscode.workspace.onDidChangeTextDocument((event) => this.changed(event)),
      vscode.workspace.onDidSaveTextDocument((document) => this.saved(document)),
      vscode.workspace.onDidCloseTextDocument((document) => this.closed(document)),
      vscode.window.onDidChangeActiveTextEditor((editor) => this.focused(editor)),
    ];
    this.focused(vscode.window.activeTextEditor);
  }

  stop() {
    for (const listener of this.listeners) listener.dispose();
    this.listeners = [];
    this.item = null;
    this.abort();
    clearTimeout(this.timer);
    this.timer = null;
    this.pending.clear();
    this.results.clear();
    this.render();
  }

  /** A keystroke: stale results and the idle timer restarted, nothing else (the text is read only after the pause). */
  changed(event) {
    const document = event && event.document;
    if (!document || !document.uri || !event.contentChanges || !event.contentChanges.length) return;
    this.touched(document, N.eligible(document.uri.scheme, document.uri.fsPath));
  }

  /** Saved: the engine reads the other files from disk, so the results pointing into it are asked again. */
  saved(document) {
    if (document && document.uri) this.touched(document, false);
  }

  touched(document, own) {
    const again = this.results.invalidate(document.uri.toString(), document.uri.fsPath);
    if (!own && !again.length) return;
    this.abort();
    if (own) this.pending.set(document.uri.toString(), document);
    for (const uri of again) {
      const open = uri === document.uri.toString() ? document : this.openDocument(uri);
      if (open) this.pending.set(uri, open);
      else this.results.drop(uri);
    }
    if (again.length) this.render();                       // stale places are never shown
    this.schedule();
  }

  focused(editor) {
    const document = editor && editor.document;
    if (document && document.uri && N.eligible(document.uri.scheme, document.uri.fsPath)
        && !this.results.fresh(document.uri.toString(), document.version)) {
      this.pending.set(document.uri.toString(), document);
      this.schedule();
    }
    this.render();
  }

  closed(document) {
    if (!document || !document.uri) return;
    this.results.drop(document.uri.toString());
    this.pending.delete(document.uri.toString());
    this.render();
  }

  openDocument(uri) {
    return (vscode.workspace.textDocuments || []).find((document) => document.uri.toString() === uri) || null;
  }

  /** Trailing idle timer: a keystroke only moves the due time; the timer re-arms itself when it fires early. */
  schedule() {
    this.dueAt = Date.now() + N.LIMITS.idleMs;
    if (!this.timer) this.arm(N.LIMITS.idleMs);
  }

  arm(ms) {
    this.timer = setTimeout(() => {
      const left = this.dueAt - Date.now();
      if (left > 0) {
        this.arm(left);
        return;
      }
      this.timer = null;
      this.flush();
    }, ms);
    if (this.timer.unref) this.timer.unref();
  }

  abort() {
    if (this.controller) this.controller.abort();
    this.controller = null;
  }

  /** The waiting documents asked, one at a time; a change meanwhile aborts and puts the rest back. */
  flush() {
    const run = (async () => {
      const batch = [...this.pending.values()];
      this.pending.clear();
      const controller = new AbortController();
      this.controller = controller;
      for (let index = 0; index < batch.length; index += 1) {
        if (controller.signal.aborted) {
          for (const document of batch.slice(index)) {
            const uri = document.uri.toString();
            if (!this.pending.has(uri)) this.pending.set(uri, document);
          }
          return;
        }
        await this.lookup(batch[index], controller.signal);
      }
      if (this.controller === controller) this.controller = null;
      this.render();
    })();
    const tracked = run.finally(() => { if (this.running === tracked) this.running = null; });
    this.running = tracked;
    return tracked;
  }

  async lookup(document, signal) {
    const uri = document.uri.toString();
    const version = document.version;
    if (this.results.fresh(uri, version)) return;                  // asked already for this version
    if (document.isClosed) {
      this.results.drop(uri);
      return;
    }
    const folder = vscode.workspace.getWorkspaceFolder && vscode.workspace.getWorkspaceFolder(document.uri);
    if (!folder || !(await this.app.client.has("next_edit"))) return;
    const text = document.getText();
    if (text.length > N.LIMITS.maxChars) {
      this.results.drop(uri);
      return;
    }
    try {
      const answer = await this.app.client.request("/api/editor/next-edit", { method: "POST", signal,
        body: { root: folder.uri.fsPath, path: document.uri.fsPath, text, limit: N.LIMITS.targets } });
      if (signal.aborted || document.version !== version) return;     // superseded: asked again after the pause
      this.results.put(uri, version, document.uri.fsPath, answer || {});
    } catch (_) {
      // aborted, an older engine, an engine refusing (not the owner's computer) or down: nothing shown
    }
  }

  current() {
    const editor = vscode.window.activeTextEditor;
    return this.results.current(editor && editor.document ? editor.document.uri.toString() : "");
  }

  render() {
    const current = this.enabled ? this.current() : null;
    if (Boolean(current) !== this.shown) {
      this.shown = Boolean(current);
      vscode.commands.executeCommand("setContext", CONTEXT_KEY, this.shown);
    }
    if (!this.item) return;
    if (!current) {
      this.item.hide();
      return;
    }
    const t = this.app.t;
    const count = current.targets.length;
    const next = current.targets[current.index % count];
    const place = next.certain ? N.placeOf(next) : t("{place} (same name: check it first)", { place: N.placeOf(next) });
    this.item.text = `$(arrow-right) ${count}`;
    const tooltip = new vscode.MarkdownString("", true);
    tooltip.appendMarkdown(`**${escapeMd(t("{count} places to update after a signature change", { count }))}**`);
    tooltip.appendMarkdown(`\n\n${escapeMd(t("Next: {place}", { place }))}\n\n`);
    tooltip.appendCodeblock(String(next.text || ""), "");
    tooltip.appendMarkdown(`\n\n${escapeMd(t("Click to jump there"))}`);
    this.item.tooltip = tooltip;
    this.item.show();
  }

  /** Opens the next place to update (the results asked again first when a change made them stale). */
  async jump() {
    const t = this.app.t;
    if (!this.enabled) {
      vscode.window.showInformationMessage(t("Turn on the setting carlegid.completion.nextEdit to jump to the next place to update"));
      return;
    }
    if (this.running) await this.running;
    if (this.pending.size) {
      clearTimeout(this.timer);
      this.timer = null;
      await this.flush();
    }
    const current = this.current();
    for (let tries = current ? current.targets.length : 0; tries > 0; tries -= 1) {
      const target = N.NextEditResults.next(current);
      if (await this.open(target)) {
        this.render();
        return;
      }
    }
    vscode.window.showInformationMessage(t("No place left to update"));
    this.render();
  }

  /** The caller's line, the cursor on the call; false when the line no longer reads as the engine saw it. */
  async open(target) {
    const before = this.openDocument(vscode.Uri.file(target.path).toString());
    if (before && !lineMatches(before, target)) return false;      // fixed in the editor, not saved yet
    let document;
    try {
      document = before || await vscode.workspace.openTextDocument(vscode.Uri.file(target.path));
    } catch (_) {
      return false;
    }
    if (!document) return false;
    const line = Math.max(0, Math.min(Number(target.line) - 1, document.lineCount - 1));
    const text = document.lineAt(line).text;
    const name = String(target.symbol || "").split(".").pop();
    const at = name ? text.indexOf(name) : -1;
    const position = new vscode.Position(line, at >= 0 ? at : text.length - text.trimStart().length);
    await vscode.window.showTextDocument(document, { selection: new vscode.Range(position, position), preview: false });
    return true;
  }

  dispose() {
    this.stop();
    for (const disposable of this.disposables) disposable.dispose();
    this.disposables = [];
  }
}

function lineMatches(document, target) {
  const line = Number(target.line) - 1;
  if (line < 0 || line >= document.lineCount) return false;
  return document.lineAt(line).text.trim().startsWith(String(target.text || "").trim());
}

function escapeMd(text) {
  return String(text).replace(/[\\`*_{}[\]()#+\-.!|<>]/g, "\\$&");
}

module.exports = { NextEditController, CONTEXT_KEY };

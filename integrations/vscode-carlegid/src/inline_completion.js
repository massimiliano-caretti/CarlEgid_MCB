/**
 * Inline tab completion (ghost text) with a small fill-in-the-middle model served by the engine
 * (POST /api/editor/complete, engine/integrations/editor_completion.py).
 *
 *  - debounced (carlegid.completion.debounceMs) and cancelled at the next keystroke: VS Code cancels the token,
 *    the HTTP request is aborted and the engine stops the model;
 *  - only the text around the cursor and the visible part of up to two other editors of the same language are sent;
 *  - the last completions are cached (typing the first characters of a suggestion keeps the rest without a request);
 *  - the engine picks the model and pauses completion when it would evict the main model or the GPU is busy;
 *    the status bar item shows the state, a click (or "CarlEgid: Toggle inline completion") turns it on / off;
 *  - an engine without the feature, or a request from another computer (owner only), turns it off quietly;
 *  - beside it, off by default (carlegid.completion.nextEdit): the next places to update after a signature change
 *    (src/next_edit.js), with its own listeners; the completion's keystroke path below does nothing more for it.
 */

"use strict";

const vscode = require("vscode");
const completion = require("../lib/completion");
const { settings } = require("./app");
const { NextEditController } = require("./next_edit");

const STATUS_REFRESH_MS = 60_000;
const RETRY_AFTER_MS = 30_000;
const TOGGLE_KEY = "carlegid.completion.enabled";

/** Waits `ms`; false when the token is cancelled first. The cancellation listener is removed either way. */
function sleep(ms, token) {
  return new Promise((resolve) => {
    let listener = null;
    const timer = setTimeout(() => {
      if (listener) listener.dispose();
      resolve(true);
    }, ms);
    if (token && token.onCancellationRequested) {
      listener = token.onCancellationRequested(() => {
        clearTimeout(timer);
        if (listener) listener.dispose();
        resolve(false);
      });
    }
  });
}

class InlineCompletion {
  constructor(app) {
    this.app = app;
    this.cache = new completion.CompletionCache();
    this.state = { available: null, model: null, reason: "" };
    this.retryAt = 0;
    this.item = vscode.window.createStatusBarItem("carlegid.completion", vscode.StatusBarAlignment.Right, 99);
    this.item.name = app.t("CarlEgid inline completion");
    this.item.command = "carlegid.toggleCompletion";
    this.timer = setInterval(() => { if (this.enabled) this.refreshStatus(); }, STATUS_REFRESH_MS);
    if (this.timer.unref) this.timer.unref();                 // never keeps the extension host alive
    this.nextEdit = new NextEditController(app);
    this.disposables = [
      this.item,
      this.nextEdit,
      vscode.languages.registerInlineCompletionItemProvider({ pattern: "**" }, this),
      vscode.workspace.onDidChangeConfiguration((event) => {
        if (event.affectsConfiguration("carlegid.completion")) this.refreshStatus();
      }),
      { dispose: () => clearInterval(this.timer) },
    ];
    this.render();
    this.item.show();
    this.refreshStatus();
  }

  /** Setting AND the per-user toggle (the command), both on. */
  get enabled() {
    const toggled = this.app.context.globalState.get(TOGGLE_KEY);
    return Boolean(settings().get("completion.enabled")) && toggled !== false;
  }

  async toggle() {
    const next = !this.enabled;
    if (next && !settings().get("completion.enabled")) {
      await vscode.workspace.getConfiguration("carlegid").update("completion.enabled", true, vscode.ConfigurationTarget.Global);
    }
    await this.app.context.globalState.update(TOGGLE_KEY, next);
    this.retryAt = 0;
    this.cache.clear();
    vscode.window.showInformationMessage(next ? this.app.t("CarlEgid inline completion on") : this.app.t("CarlEgid inline completion off"));
    await this.refreshStatus();
  }

  async refreshStatus() {
    if (!this.enabled) {
      this.render();
      return;
    }
    try {
      if (!(await this.app.client.has("complete"))) {
        this.state = { available: false, model: null, reason: "unsupported" };
      } else {
        const status = await this.app.client.request("/api/editor/complete/status");
        this.state = { available: Boolean(status && status.available), model: (status && status.model) || null,
          reason: (status && status.reason) || "" };
      }
    } catch (error) {
      this.state = { available: false, model: null, reason: error.status === 403 ? "forbidden" : "unreachable" };
    }
    this.render();
  }

  render() {
    const t = this.app.t;
    const tooltip = new vscode.MarkdownString("", true);
    if (!this.enabled) {
      this.item.text = "$(circle-slash) Tab";
      tooltip.appendMarkdown(escapeMd(t("CarlEgid inline completion is off: click to turn it on")));
    } else if (this.state.available === false) {
      this.item.text = "$(warning) Tab";
      tooltip.appendMarkdown(escapeMd(t(completion.REASON_TEXTS[this.state.reason] || completion.REASON_TEXTS.error)));
      tooltip.appendMarkdown(`\n\n${escapeMd(t("Click to turn inline completion off"))}`);
    } else {
      this.item.text = "$(sparkle) Tab";
      const model = this.state.model ? t("Model: {model}", { model: this.state.model }) : t("Inline completion is on");
      tooltip.appendMarkdown(`**${escapeMd(t("CarlEgid inline completion"))}** — ${escapeMd(model)}`);
      if (this.state.reason === "resident") tooltip.appendMarkdown(`\n\n${escapeMd(t("Using the loaded model (no extra model is loaded for completion)"))}`);
      tooltip.appendMarkdown(`\n\n${escapeMd(t("Click to turn inline completion off"))}`);
    }
    this.item.tooltip = tooltip;
  }

  /** Visible part of other editors of the same language (a few lines of related code). */
  related(document) {
    const candidates = [];
    for (const editor of vscode.window.visibleTextEditors || []) {
      const other = editor.document;
      if (!other || other === document || other.uri.toString() === document.uri.toString()) continue;
      if (other.languageId !== document.languageId || other.uri.scheme !== "file") continue;
      const range = (editor.visibleRanges || [])[0];
      candidates.push({ path: vscode.workspace.asRelativePath(other.uri), text: range ? other.getText(range) : "" });
    }
    return completion.relatedSnippets(candidates, settings().get("completion.relatedChars") ?? completion.LIMITS.relatedChars);
  }

  async provideInlineCompletionItems(document, position, context, token) {
    if (!this.enabled || !document || !["file", "untitled"].includes(document.uri.scheme)) return undefined;
    if (this.state.available === false && Date.now() < this.retryAt) return undefined;
    // Only the text around the cursor is read (one character more on each side, so windowAround still sees whether
    // it cut the text): a keystroke in a large file never copies the whole document
    const offset = document.offsetAt(position);
    const start = Math.max(0, offset - completion.LIMITS.prefixChars - 1);
    const end = offset + completion.LIMITS.suffixChars + 1;          // positionAt clamps to the end of the document
    const text = document.getText(new vscode.Range(document.positionAt(start), document.positionAt(end)));
    const { prefix, suffix } = completion.windowAround(text, offset - start);
    if (!completion.shouldComplete(prefix, suffix)) return undefined;
    const range = new vscode.Range(position, position);
    const cached = this.cache.get(prefix, suffix);
    if (cached !== null) return cached ? [new vscode.InlineCompletionItem(cached, range)] : undefined;

    const debounce = Number(settings().get("completion.debounceMs") ?? 150);
    if (!(await sleep(Math.max(0, debounce), token)) || (token && token.isCancellationRequested)) return undefined;
    const controller = new AbortController();
    const cancel = token && token.onCancellationRequested ? token.onCancellationRequested(() => controller.abort()) : null;
    try {
      const result = await this.app.client.request("/api/editor/complete", {
        method: "POST", signal: controller.signal,
        body: { prefix, suffix, language: document.languageId, path: vscode.workspace.asRelativePath(document.uri),
          related: this.related(document) },
      });
      if (!result || (token && token.isCancellationRequested)) return undefined;
      if (!result.model) {
        this.state = { available: false, model: null, reason: result.reason || "error" };
        this.retryAt = Date.now() + RETRY_AFTER_MS;
        this.render();
        return undefined;
      }
      if (this.state.available !== true || this.state.model !== result.model) {
        this.state = { available: true, model: result.model, reason: result.reason || "ok" };
        this.render();
      }
      const insert = String(result.completion || "");
      this.cache.put(prefix, suffix, insert);
      return insert ? [new vscode.InlineCompletionItem(insert, range)] : undefined;
    } catch (error) {
      if (error && error.name === "AbortError") return undefined;
      const reason = error.status === 404 ? "unsupported" : error.status === 403 ? "forbidden" : error.status ? "error" : "unreachable";
      this.state = { available: false, model: null, reason };
      this.retryAt = Date.now() + RETRY_AFTER_MS;
      this.render();
      return undefined;
    } finally {
      if (cancel) cancel.dispose();
    }
  }

  dispose() {
    for (const disposable of this.disposables) disposable.dispose();
  }
}

function escapeMd(text) {
  return String(text).replace(/[\\`*_{}[\]()#+\-.!|<>]/g, "\\$&");
}

module.exports = { InlineCompletion, sleep };

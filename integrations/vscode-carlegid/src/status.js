/**
 * Status bar item: the phase of the running turn, elapsed time, tokens and the context gauge
 * ("$(sync~spin) Thinking… 34s · ↓1.2k · 9.8k/16k"), the hunks waiting for review and the todo progress when idle.
 * When idle it also shows the first line of the owner's status line script (interface.status_line_command,
 * POST /api/status-line), refreshed at the end of every turn, when it is short (SCRIPT_MAX_CHARS).
 * Click: opens the CarlEgid panel.
 */

"use strict";

const vscode = require("vscode");
const render = require("../lib/render");

const TICK_MS = 1000;
const SCRIPT_MAX_CHARS = 40;

/** The script's line as status bar text: short only, and "$(" never turns into an icon. */
function scriptLine(result) {
  const text = result && result.configured ? String(result.text || "").trim() : "";
  return text && text.length <= SCRIPT_MAX_CHARS ? text.replace(/\$\(/g, "$\u200b(") : "";
}

class StatusBar {
  constructor(app) {
    this.app = app;
    this.item = vscode.window.createStatusBarItem("carlegid.status", vscode.StatusBarAlignment.Right, 100);
    this.item.name = "CarlEgid";
    this.item.command = "carlegid.openChat";
    this.reachable = true;
    this.pendingHunks = 0;
    this.timer = null;
    this.scriptText = "";
    this.subscriptions = [
      app.on("turnStart", () => this.start()),
      app.on("event", (event) => { if (event.type === "activity" || event.type === "attachment") this.render(); }),
      app.on("turnEnd", () => { this.stop(); this.loadScript(); }),
      app.on("options", () => this.render()),
      app.on("session", () => { this.render(); this.loadScript(); }),
      app.on("version", () => this.render()),
    ];
    this.render();
    this.item.show();
  }

  setReachable(reachable) {
    this.reachable = reachable;
    this.render();
  }

  setPendingHunks(count) {
    this.pendingHunks = count;
    this.render();
  }

  start() {
    clearInterval(this.timer);
    this.timer = setInterval(() => this.render(), TICK_MS);
    this.render();
  }

  stop() {
    clearInterval(this.timer);
    this.timer = null;
    this.render();
  }

  /** The owner's status line script for the panel's chat (nothing when none is configured). */
  async loadScript() {
    const id = this.app.conversationId;
    if (!id || !this.app.client) return;
    try {
      const result = await this.app.client.request("/api/status-line", {
        method: "POST", body: { conversation_id: id, model: this.app.options().model || null } });
      this.scriptText = scriptLine(result);
    } catch (_) {
      this.scriptText = "";
    }
    this.render();
  }

  todoProgress() {
    const todos = [...this.app.attachments].reverse().find((a) => a.kind === "todos");
    if (!todos || !(todos.items || []).length) return "";
    const done = todos.items.filter((item) => item.status === "completed").length;
    return `${done}/${todos.items.length}`;
  }

  render() {
    const t = this.app.t;
    const activity = this.app.activity;
    const tooltip = new vscode.MarkdownString("", true);
    if (this.app.busy && activity) {
      const extra = (Date.now() - this.app.activityAt) / 1000;
      const parts = render.activityParts(activity, t, extra);
      const progress = this.todoProgress();
      this.item.text = `$(sync~spin) ${render.statusText(activity, t, extra)}${progress ? ` · $(checklist) ${progress}` : ""}`;
      this.item.backgroundColor = parts.level === "danger" ? new vscode.ThemeColor("statusBarItem.errorBackground")
        : parts.level === "warning" ? new vscode.ThemeColor("statusBarItem.warningBackground") : undefined;
      tooltip.appendMarkdown(`**CarlEgid** — ${escapeMd(parts.phase)}\n\n`);
      if (activity.model) tooltip.appendMarkdown(`${escapeMd(t("Model"))}: ${codeSpan(activity.model)}\n\n`);
      if (parts.context) tooltip.appendMarkdown(`${escapeMd(t("Context in use"))}: ${escapeMd(parts.context)}\n\n`);
      tooltip.appendMarkdown(escapeMd(t("Click to open the CarlEgid panel")));
    } else if (!this.reachable) {
      this.item.text = "$(debug-disconnect) CarlEgid";
      this.item.backgroundColor = undefined;
      tooltip.appendMarkdown(escapeMd(t("CarlEgid engine not reachable: start it with scripts/launch/start_carlegid.sh")));
    } else {
      const review = this.pendingHunks ? ` · $(diff) ${this.pendingHunks}` : "";
      const mode = this.app.options().planMode ? ` · $(checklist) ${t("Plan")}`
        : this.app.options().acceptEdits ? ` · $(edit) ${t("Accept edits")}` : "";
      const who = this.app.session ? this.app.session.label() : "";
      const named = this.app.engineVersion ? `CarlEgid ${this.app.engineVersion}` : "CarlEgid";
      const script = this.scriptText ? ` · ${this.scriptText}` : "";
      this.item.text = `$(hubot) ${named}${who ? ` · ${who}` : ` · $(account) ${t("signed out")}`}${mode}${review}${script}`;
      this.item.backgroundColor = undefined;
      tooltip.appendMarkdown(escapeMd(this.pendingHunks
        ? t("{count} changes waiting for your review", { count: this.pendingHunks })
        : t("Click to open the CarlEgid panel")));
    }
    this.item.tooltip = tooltip;
  }

  dispose() {
    clearInterval(this.timer);
    for (const subscription of this.subscriptions) subscription.dispose();
    this.item.dispose();
  }
}

function escapeMd(text) {
  return String(text).replace(/[\\`*_{}[\]()#+\-.!|<>]/g, "\\$&");
}

/** Inline code: Markdown escapes are shown literally inside it, so the text goes in as is (backticks dropped). */
function codeSpan(text) {
  return `\`${String(text).replace(/`/g, "")}\``;
}

module.exports = { StatusBar, escapeMd, codeSpan, scriptLine };

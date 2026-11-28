/**
 * Several chats open at once, from the chat panel (engine/agents/chat/chat_links.py, engine/api/routes/chat/links.py;
 * the web interface's counterpart is interface/js/components/chat_links.js).
 *
 *  - the panel reports its chat every few seconds while it is open (POST /api/chats/open {current}), like a tab of
 *    the web interface, so the other chats (tabs, windows, other VS Code windows) can list it. The answer carries the
 *    messages other chats sent to this chat while it was idle: they are drawn in the panel, marked as coming from
 *    another chat (a running turn gets them on its own stream, as "user_interjection" events); a callback CarlEgid
 *    wrote here because the person asked for it (engine/assistant/scheduler/callbacks.py) redraws the chat;
 *  - "/chats" (and the "Open chats" command): the user's open chats by name with their state; open one in the panel
 *    or in the browser, or send it a message from this chat.
 *
 * A message from another chat is information: the panel never treats it as the user's approval of anything (it has
 * no button and it decides no pending permission; the engine frames it the same way for the model).
 */

"use strict";

const vscode = require("vscode");

const REPORT_INTERVAL_MS = 20000;
const MAX_REPORT_INTERVAL_MS = 300000;      // after failures (turned off on this engine, engine restarting)

/** The label of a chat's state (pure). */
function stateText(state, t) {
  if (state === "running") return t("Working");
  if (state === "queued") return t("Waiting for the model");
  if (state === "idle") return t("Idle");
  return String(state || "");
}

/** What the engine did with a sent message, for the user (pure). */
function deliveredText(result, t) {
  const name = (result && result.title) || "";
  if (result && result.delivered === "live") return t("Sent to “{name}”: it reads it at its next step", { name });
  if (result && result.delivered === "after_turn") return t("Sent to “{name}”: it gets it when its answer ends", { name });
  return t("Sent to “{name}”", { name });
}

class ChatLinks {
  /**
   * @param {object} app the extension's app (client, conversationId, busy, setConversation, interfaceUrl, t)
   * @param {{ post: Function, visible: () => boolean }} panel
   */
  constructor(app, panel) {
    this.app = app;
    this.panel = panel;
    this.timer = null;
    this.delay = REPORT_INTERVAL_MS;
    this.waiting = [];                       // messages received during a turn: drawn when it ends
    this.running = false;
  }

  get t() {
    return this.app.t;
  }

  /** Reports start with the panel and stop when it closes. */
  start() {
    if (this.running) return;
    this.running = true;
    this.report();
  }

  stop() {
    this.running = false;
    clearTimeout(this.timer);
    this.timer = null;
    this.waiting = [];
  }

  /** One report of the panel's chat; the next one is scheduled (slower after failures). */
  async report() {
    clearTimeout(this.timer);
    const current = this.app.conversationId;
    if (current) {
      try {
        const answer = await this.app.client.request("/api/chats/open", { method: "POST", body: { current } });
        for (const notice of (answer && answer.notices) || []) this.received(notice, current);
        this.delay = REPORT_INTERVAL_MS;
      } catch (_) {
        this.delay = Math.min(this.delay * 2, MAX_REPORT_INTERVAL_MS);
      }
    }
    if (!this.running) return;
    clearTimeout(this.timer);                // a report started meanwhile (another chat opened) keeps one timer only
    this.timer = setTimeout(() => this.report(), this.delay);
  }

  /** A message another chat sent to this one while it was idle (already saved in the chat by the engine). */
  received(notice, conversationId) {
    const message = notice && notice.message;
    if (!message || this.app.conversationId !== conversationId) return;
    if (notice.kind === "callback") {
      // CarlEgid wrote first, as the person asked (engine/assistant/scheduler/callbacks.py): the chat is redrawn
      if (!this.app.busy && this.panel.reload) this.panel.reload();
      if (!this.panel.visible()) vscode.window.showInformationMessage(this.t("CarlEgid wrote to you"));
      return;
    }
    if (this.app.busy) this.waiting.push(message);
    else this.panel.post({ type: "chatMessage", message });
    if (!this.panel.visible()) {
      vscode.window.showInformationMessage(notice.from_title
        ? this.t("Message from the chat “{name}”", { name: notice.from_title }) : this.t("Message from another chat"));
    }
  }

  /** End of a turn: the messages that arrived meanwhile are drawn below it. */
  turnEnded() {
    const waiting = this.waiting;
    this.waiting = [];
    for (const message of waiting) this.panel.post({ type: "chatMessage", message });
  }

  /** "/chats": pick one of the other open chats, then open it or send it a message. */
  async openChats() {
    const t = this.t;
    const current = this.app.conversationId;
    let chats;
    try {
      const answer = await this.app.client.request("/api/chats/open");      // read-only: the report keeps the notices
      chats = (answer && answer.chats) || [];
    } catch (error) {
      vscode.window.showWarningMessage(t("Not available: {error}", { error: error.message }));
      return undefined;
    }
    const others = chats.filter((chat) => chat && chat.id && chat.id !== current);
    if (!others.length) {
      vscode.window.showInformationMessage(t("No other chat is open. Open another chat in the browser or in another VS Code window to work on two at once."));
      return undefined;
    }
    const chat = await vscode.window.showQuickPick(others.map((item) => ({
      label: item.title || item.id, description: stateText(item.state, t), chat: item,
    })), { placeHolder: t("Open chats: a message sent to another chat is information there, it never approves anything") });
    if (!chat) return undefined;
    const actions = [
      { label: t("Send a message"), action: "send" },
      { label: t("Open here"), action: "open" },
      { label: t("Open in the browser"), action: "browser" },
    ];
    const choice = await vscode.window.showQuickPick(actions, { placeHolder: chat.label });
    if (!choice) return undefined;
    if (choice.action === "open") {
      if (this.app.busy) {
        vscode.window.showWarningMessage(t("Wait for CarlEgid to finish answering"));
        return undefined;
      }
      await this.app.setConversation(chat.chat.id);
      return chat.chat.id;
    }
    if (choice.action === "browser") {
      return vscode.env.openExternal(vscode.Uri.parse(this.app.interfaceUrl(`/#/c/${chat.chat.id}`)));
    }
    const text = await vscode.window.showInputBox({ prompt: t("Message for “{name}”", { name: chat.label }) });
    if (!text || !text.trim()) return undefined;
    return this.send(chat.chat.id, text.trim());
  }

  /** Sends `text` to the chat `target` (id or name) from the panel's chat, or from the list when there is none. */
  async send(target, text) {
    const current = this.app.conversationId;
    const path = current ? `/api/chat/${current}/send-to-chat` : "/api/chats/send";
    try {
      const result = await this.app.client.request(path, { method: "POST", body: { target, message: text } });
      vscode.window.showInformationMessage(deliveredText(result, this.t));
      return result;
    } catch (error) {
      vscode.window.showWarningMessage(this.t("Message not sent: {error}", { error: error.message }));
      return undefined;
    }
  }
}

module.exports = { ChatLinks, stateText, deliveredText, REPORT_INTERVAL_MS, MAX_REPORT_INTERVAL_MS };

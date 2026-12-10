/**
 * The "/" commands of the chat panel that the web interface has as dialogs (the same set as its slash_commands.js):
 *
 *   /rename [name]   renames the chat (PATCH /api/conversations/{id}, the archive's rename); alone: an input box with
 *                    the current name
 *   /fork [name]     a new chat continuing from the last answer (POST /api/conversations/{id}/fork); this one stays
 *   /resume          the interrupted chat if there is one, else the list of past chats
 *   /rewind          undo the file changes from a chosen turn (restore points); restarting the conversation from a
 *                    message opens the web interface, where messages can be edited
 *   /export          the chat as Markdown or JSON, opened as an unsaved document
 *   /context         context use of the last request by part (GET /api/conversations/{id}/context), as a document
 *   /status          engine, Ollama, loaded models and memory, as a document
 *   /doctor          the health checks (GET /api/system/doctor), as a document
 *   /chats           the user's open chats: open one, or send it a message (src/chat_links.js)
 *   /add-dir [path]  the chat's added working folders; /worktree  the chat's isolated git worktree (src/chat_workspace.js)
 *   /<skill> or /<namespace:command> [arguments]   a skill or file command of the project (the list:
 *                    "list-commands" -> GET /api/conversations/{id}/commands); the webview sends the message as it is
 *   /goal [text]     the chat's goal (POST /api/loops/goal): "<objective> [budget] [until <check>]", pause, resume
 *                    [budget], stop; alone: its status (iterations, budget used, last check)
 *   /board           the web agents board in the browser (#/board): the live sessions and the projects run
 *                    by several agents, with the same project and task ids as `carlegid project` (PC-7.1)
 *   /stats, /hooks, /permissions   open the same dialogs of the web interface in the browser (#/c/<id>/command/<name>);
 *                    the hooks of every event (edits, tool calls, prompt submit, turn stop, chat start) are edited
 *                    there, in the project settings
 *
 * Every change still asks: the file undo goes through ReviewController.undoTurn (modal confirmation).
 */

"use strict";

const vscode = require("vscode");
const { ChatWorkspace } = require("./chat_workspace");
const { chooseEngine } = require("./engine_choice");

const BROWSER_COMMANDS = ["stats", "hooks", "permissions", "library"];   // library: Agents-L's "Create or manage agents"
const PART_LABELS = {
  system: "System prompt", tools: "Tool definitions", memories: "Memories", documents: "Documents",
  turn_context: "Context of the turn (time, place, project map...)", conversation: "Conversation",
};
const STATUS_SYMBOLS = { ok: "✔", warn: "!", fail: "✖", info: "·" };

/** Markdown table of a /context breakdown (pure: tested in node). */
function contextMarkdown(data, t) {
  if (!data || !data.available) {
    return `# ${t("Context in use")}\n\n${t("No request has been sent to the model in this chat since CarlEgid started: send a message to see the breakdown.")}\n\n`
      + t("The saved conversation is about {tokens} tokens ({count} messages).",
        { tokens: Number((data && data.conversation) || 0).toLocaleString(), count: (data && data.messages) || 0 }) + "\n";
  }
  const window = data.num_ctx || data.total || 0;
  const rows = (data.parts || []).map((part) => {
    const percent = window ? Math.round((part.tokens / window) * 1000) / 10 : 0;
    return `| ${t(PART_LABELS[part.id] || part.id)} | ${Number(part.tokens).toLocaleString()} | ${percent}% |`;
  });
  return [
    `# ${t("Context in use")}`, "",
    t("Last request to {model}: what it contained, by part (estimated tokens).", { model: data.model }), "",
    `| ${t("Part")} | ${t("Tokens")} | % |`, "|---|---:|---:|", ...rows,
    `| **${t("Total")}** | ${Number(data.total).toLocaleString()} | |`, "",
    data.num_ctx ? t("Context window: {window} tokens, {free} still free (the answer needs room too).",
      { window: Number(data.num_ctx).toLocaleString(), free: Number(data.free).toLocaleString() }) : t("Context window: not reported"),
    "",
  ].join("\n");
}

/** Markdown of the health checks (pure). */
function doctorMarkdown(report, t) {
  const lines = [`# ${t("Health")}`, ""];
  let group = null;
  for (const row of (report && report.checks) || []) {
    if (row.group !== group) {
      group = row.group;
      lines.push("", `## ${row.group}`, "");
    }
    lines.push(`- ${STATUS_SYMBOLS[row.status] || "·"} **${row.title}**${row.detail ? `: ${row.detail}` : ""}`
      + (row.hint && (row.status === "warn" || row.status === "fail") ? `  \n  \`${row.hint}\`` : ""));
  }
  const counts = (report && report.counts) || {};
  lines.push("", t("{ok} ok, {warn} warnings, {fail} failures · no model was used · {ms} ms",
    { ok: counts.ok || 0, warn: counts.warn || 0, fail: counts.fail || 0, ms: (report && report.elapsed_ms) || 0 }), "");
  return lines.join("\n");
}

class ChatCommands {
  /**
   * @param {object} app the extension's app (client, conversationId, setConversation, interfaceUrl, t, busy)
   * @param {{ post: Function, refreshTitle: Function, undoTurn: Function, showConversations: Function,
   *          links?: import("./chat_links").ChatLinks }} panel
   */
  constructor(app, panel) {
    this.app = app;
    this.panel = panel;
    this.workspace = new ChatWorkspace(app);
  }

  get t() {
    return this.app.t;
  }

  warn(text) {
    vscode.window.showWarningMessage(text);
  }

  needChat() {
    const id = this.app.conversationId;
    if (!id) this.warn(this.t("Send a message first: there is no chat yet."));
    return id;
  }

  async run(name, argument = "") {
    const value = String(argument || "").trim();
    switch (name) {
      case "rename": return this.rename(value);
      case "fork": return this.fork(value);
      case "resume": return this.resume();
      case "rewind": return this.rewind();
      case "export": return this.exportChat();
      case "context": return this.context();
      case "status": return this.status();
      case "doctor": return this.doctor();
      case "chats": return this.panel.links ? this.panel.links.openChats() : undefined;
      case "add-dir": return this.needChat() ? this.workspace.addDir(this.app.conversationId, value) : undefined;
      case "worktree": return this.needChat() ? this.workspace.worktree(this.app.conversationId) : undefined;
      case "goal": return this.needChat() ? this.goal(value) : undefined;
      case "list-commands": return this.listCommands();
      case "board": return this.openBoard();
      case "engine": return chooseEngine(this.app, this.app.options().model);      // the model's engine (src/engine_choice.js)
      default:
        if (BROWSER_COMMANDS.includes(name)) return this.openInBrowser(name);
        return undefined;
    }
  }

  /**
   * The chat's skills and file commands for the webview's "/" menu (GET /api/conversations/{id}/commands): the
   * webview sends "/name arguments" as a normal message, the engine runs it. No chat or an error: an empty list.
   */
  async listCommands() {
    const id = this.app.conversationId;
    let items = [];
    if (id) {
      try {
        const reply = await this.app.client.request(`/api/conversations/${id}/commands`);
        items = Array.isArray(reply && reply.commands) ? reply.commands : [];
      } catch (_) {
        items = [];                                          // a network user, an older engine: the built-ins only
      }
    }
    if (this.app.conversationId === id) this.panel.post({ type: "fileCommands", items });
    return items;
  }

  /** "/goal ...": the engine parses the text (start, pause, resume, stop, status) and answers with a message. */
  async goal(value) {
    try {
      const reply = (await this.app.client.request("/api/loops/goal", { method: "POST", body: { conversation_id: this.app.conversationId, text: value } })) || {};
      const text = reply.message_key ? this.t(reply.message_key, reply.message_params || {}) : String(reply.message || "");
      if (text) vscode.window.showInformationMessage(text);
      return reply;
    } catch (error) {
      vscode.window.showErrorMessage(String(error.message || error));
      return undefined;
    }
  }

  async rename(value) {
    const id = this.app.conversationId;
    let name = value;
    if (!name) {
      const conversation = id ? await this.app.client.request(`/api/conversations/${id}`) : null;
      const current = (conversation && conversation.title) || (!id && this.app.pendingTitle) || "";
      name = await vscode.window.showInputBox({ prompt: this.t("New name of the chat"), value: current });
    }
    name = String(name || "").split(/\s+/).filter(Boolean).join(" ").slice(0, 120);
    if (!name) return undefined;
    if (!id) {
      // A new chat before its first message does not exist yet: it is created with this name (as in the web chat)
      this.app.pendingTitle = name;
      this.panel.post({ type: "title", title: name });
      vscode.window.showInformationMessage(this.t("The chat will be called \"{name}\"", { name }));
      return name;
    }
    await this.app.client.request(`/api/conversations/${id}`, { method: "PATCH", body: { title: name } });
    this.panel.post({ type: "title", title: name });
    vscode.window.showInformationMessage(this.t("Chat renamed: {name}", { name }));
    return name;
  }

  async fork(value) {
    const id = this.needChat();
    if (!id) return undefined;
    if (this.app.busy) {
      this.warn(this.t("Wait for CarlEgid to finish answering"));
      return undefined;
    }
    const conversation = await this.app.client.request(`/api/conversations/${id}`);
    const last = [...((conversation && conversation.messages) || [])].reverse().find((m) => m.role === "assistant" && m.id);
    if (!last) {
      this.warn(this.t("No answer to continue from yet."));
      return undefined;
    }
    const fork = await this.app.client.request(`/api/conversations/${id}/fork`,
      { method: "POST", body: { message_id: last.id, title: value || null } });
    if (!fork || !fork.id) {
      this.warn(this.t("The engine did not create the new chat."));
      return undefined;
    }
    await this.app.setConversation(fork.id);
    vscode.window.showInformationMessage(this.t("New chat from here: the original chat is unchanged"));
    return fork;
  }

  async resume() {
    const items = await this.app.client.request("/api/conversations");
    const interrupted = (items || []).find((item) => item && item.interrupted);
    if (interrupted) {
      await this.app.setConversation(interrupted.id);
      vscode.window.showInformationMessage(this.t("Interrupted chat reopened: {title}", { title: interrupted.title || "" }));
      return interrupted.id;
    }
    return this.panel.showConversations();
  }

  async rewind() {
    const id = this.needChat();
    if (!id) return undefined;
    const points = await this.app.client.request(`/api/conversations/${id}/checkpoints`) || [];
    const browser = { label: `$(link-external) ${this.t("Restart the conversation from a message (in the browser)")}`, browser: true };
    const picks = [...points].reverse().map((point) => ({
      label: point.label || this.t("Turn {id}", { id: point.id }),
      description: String(point.created_at || "").replace("T", " ").slice(0, 16),
      detail: this.t("Undo the files from here: {files}", { files: (point.files || []).map((f) => String(f).split(/[\\/]/).pop()).join(", ") }),
      point,
    }));
    const choice = await vscode.window.showQuickPick([...picks, browser], { placeHolder: this.t("Rewind: choose where to go back to") });
    if (!choice) return undefined;
    if (choice.browser) return this.openInBrowser("rewind");
    return this.panel.undoTurn(choice.point.id);             // asks for confirmation (modal)
  }

  async exportChat() {
    const id = this.needChat();
    if (!id) return undefined;
    const choice = await vscode.window.showQuickPick([
      { label: "Markdown", format: "md", language: "markdown" }, { label: "JSON", format: "json", language: "json" },
    ], { placeHolder: this.t("Export the chat") });
    if (!choice) return undefined;
    const response = await this.app.client.raw(`/api/conversations/${id}/export?format=${choice.format}`);
    return this.showDocument(await response.text(), choice.language);
  }

  async context() {
    const id = this.needChat();
    if (!id) return undefined;
    return this.showDocument(contextMarkdown(await this.app.client.request(`/api/conversations/${id}/context`), this.t));
  }

  async status() {
    const t = this.t;
    let health = null;
    let resources = null;
    try { health = await this.app.client.request("/api/health"); } catch (_) { /* engine down */ }
    try { resources = await this.app.client.request("/api/system/resources"); } catch (_) { /* secondary */ }
    const lines = [`# ${t("Status")}`, "",
      `- ${t("Engine")}: ${health ? t("running") : t("not reachable")}`,
      `- Ollama: ${health && health.ollama ? t("ok") : t("not reachable")}`,
      `- ComfyUI: ${health && health.comfyui ? t("running") : t("off")}`];
    if (resources && resources.gpu) {
      lines.push(`- GPU: ${resources.gpu.available ? `${(resources.gpu.used_mb / 1024).toFixed(1)}/${(resources.gpu.total_mb / 1024).toFixed(1)} GB` : "n/a"}`);
    }
    for (const model of (resources && resources.models) || []) {
      lines.push(`- ${model.name}: ${model.gpu_percent}% GPU / ${model.cpu_percent}% CPU${model.context ? ` · ${t("context {size}k", { size: Math.round(model.context / 1024) })}` : ""}`);
    }
    return this.showDocument(`${lines.join("\n")}\n`);
  }

  async doctor() {
    const root = this.app.workspaceFolder ? this.app.workspaceFolder() : "";
    const report = await vscode.window.withProgress(
      { location: vscode.ProgressLocation.Notification, title: this.t("Checking..."), cancellable: false },
      () => this.app.client.request(`/api/system/doctor${root ? `?project=${encodeURIComponent(root)}` : ""}`));
    return this.showDocument(doctorMarkdown(report, this.t));
  }

  /** The web agents board (#/board): the live sessions and the projects of several agents (PC-7.1). */
  openBoard() {
    return vscode.env.openExternal(vscode.Uri.parse(this.app.interfaceUrl("/#/board")));
  }

  openInBrowser(name) {
    const id = this.app.conversationId;
    const url = this.app.interfaceUrl(id ? `/#/c/${id}/command/${name}` : `/#/command/${name}`);
    return vscode.env.openExternal(vscode.Uri.parse(url));
  }

  async showDocument(content, language = "markdown") {
    const document = await vscode.workspace.openTextDocument({ content, language });
    await vscode.window.showTextDocument(document, { viewColumn: vscode.ViewColumn.Beside, preview: true });
    return document;
  }
}

module.exports = { ChatCommands, contextMarkdown, doctorMarkdown, BROWSER_COMMANDS };

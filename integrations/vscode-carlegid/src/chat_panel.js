/**
 * Chat panel (webview), laid out like the chat of an agentic IDE: header with the chat title, past chats, new chat
 * and more actions; the conversation with every tool call as a compact row (output / diff folded); the activity line,
 * the permission prompt and the input box (mode, @ context, / commands, model, effort, verification, send / stop).
 * `@` mentions in the input (@file, @folder, @symbol, @problems, @terminal, @git-diff): the webview asks for the
 * completion list, the mentions of a sent message are resolved here (src/mentions.js) into context cards.
 * Plan -> act: the "Plan first" switch follows the chat (conversation.plan_mode, as in the web interface); a plan
 * card waits for Approve and run / Edit plan / Discard (also offered in a notification while the panel is hidden).
 *
 * The webview (media/chat*.js in the order of lib/webview_scripts.js, with lib/render.js for the HTML of the cards)
 * only displays and reports clicks;
 * every request to the engine is made here. A permission request is decided ONLY by a click of the user (in the
 * panel, or in the notification shown while the panel is hidden): nothing is ever approved automatically.
 */

"use strict";

const crypto = require("crypto");
const fs = require("fs");
const path = require("path");
const vscode = require("vscode");
const { tableFor } = require("../lib/l10n");
const { forwarded } = require("./chat_forward");
const { WEBVIEW_SCRIPTS } = require("../lib/webview_scripts");
const { formatMention } = require("../lib/mentions");
const { audioType, mediaKind, playableFile, playerHtml, resolveChatFile } = require("../lib/media_files");
const { VoiceInput } = require("./voice_input"), { ToolTabs } = require("./tool_tabs");
const { ChatCommands } = require("./chat_commands"), { engineSelectorOn } = require("./engine_choice");
const { ChatLinks } = require("./chat_links"), { webSwitches } = require("./web_switches");
const { agentsBlock, askSideQuestion, deleteConversation, deleteMessage, exitPlanMode, queuedMessage } = require("./chat_message_requests");
const { mentionLabel } = require("./app"), { chatMode, modeOptions } = require("../lib/permission_mode");
const { chatLabels } = require("../lib/speaker_label"), { prewarm } = require("./prewarm");
const OWN_COMMANDS = { reviewDiff: "carlegid.reviewDiff", initProject: "carlegid.initProject", companion: "carlegid.openCompanion" };

const EFFORTS = ["auto", "fast", "normal", "deep", "heavy"];
const MAX_ATTACHMENTS = 10;
const MAX_ATTACHMENT_BYTES = 50 * 1024 * 1024;     // per file (the engine accepts more; the extension reads it in memory)
const MAX_PREVIEW_BYTES = 2 * 1024 * 1024;         // images up to this size get a thumbnail on their chip
const VERIFICATION_LEVELS = ["", "off", "light", "standard", "thorough"];
const MEMORY_POLL_MS = 60000;                      // memory clock: engine asked this often while the panel is visible
const MEMORY_AFTER_TURN_MS = 1500;                 // ... and this long after a turn ends

// Names of the code fences that differ from VS Code's language ids
const LANGUAGE_IDS = { py: "python", js: "javascript", ts: "typescript", sh: "shellscript", bash: "shellscript", zsh: "shellscript",
  yml: "yaml", md: "markdown", rs: "rust", kt: "kotlin", cs: "csharp", "c++": "cpp", rb: "ruby", ps1: "powershell" };

function languageId(fence) {
  const name = String(fence || "").toLowerCase();
  return LANGUAGE_IDS[name] || name;
}

/** The nonce of the webview's scripts (CSP): unpredictable, from the system's secure random source. */
function nonce() {
  return crypto.randomBytes(16).toString("hex");
}

class ChatPanel {
  constructor(app, hooks) {
    this.app = app;
    this.hooks = hooks;              // {openDiff(path), openReview(), undoTurn(checkpoint), openFile(path, line), openRun(), mentions}
    this.panel = null;
    this.ready = false;
    this.starting = false;           // init() is drawing the panel: its own snapshot goes first, the events wait
    this.queue = [];
    this.voice = new VoiceInput(app, app.language);
    this.tabs = new ToolTabs(app, hooks);
    // Several chats open at once: this panel reports its chat (listed by the other chats) and receives their messages
    this.links = new ChatLinks(app, { post: (message) => this.post(message), visible: () => this.visible,
                                      reload: () => this.loadHistory() });
    // "/rename", "/fork", "/context", "/status", "/doctor", "/rewind", "/export", "/resume", "/chats", "/add-dir",
    // "/worktree" and the browser dialogs
    this.commands = new ChatCommands(app, {
      links: this.links,
      post: (message) => this.post(message),
      refreshTitle: () => this.refreshTitle(),
      undoTurn: (checkpoint) => this.hooks.undoTurn(checkpoint),
      showConversations: async () => this.post({ type: "conversations", items: await this.conversations(), current: this.app.conversationId }),
    });
    this.subscriptions = [
      ...forwarded(app, (message) => this.post(message)),   // user, version, options
      app.on("event", (event) => this.onEngineEvent(event)),
      app.on("turnStart", () => this.post({ type: "busy", busy: true })),
      app.on("turnEnd", (data) => {
        this.post({ type: "turnEnd", ...data });
        this.links.turnEnded();
        this.refreshTitle();
        setTimeout(() => this.refreshMemory(), MEMORY_AFTER_TURN_MS);
      }),
      app.on("conversation", () => {
        this.links.waiting = [];                       // messages of the previous chat: they are in its history
        this.loadHistory().then(() => this.refreshMemory(true));
        if (this.panel) this.links.report();           // the new chat is listed by the others at once
      }),
      vscode.window.onDidChangeActiveTextEditor(() => this.postActiveFile()),
    ];
  }

  get visible() {
    return Boolean(this.panel && this.panel.visible);
  }

  show(preserveFocus = false, revived = null) {
    if (this.panel) {
      this.panel.reveal(undefined, preserveFocus);
      return this.panel;
    }
    const [media, lib] = ["media", "lib"].map((name) => vscode.Uri.joinPath(this.app.context.extensionUri, name));
    if (revived) revived.webview.options = { enableScripts: true, localResourceRoots: [media, lib] };
    this.panel = revived || vscode.window.createWebviewPanel("carlegid.chat", "CarlEgid",
      { viewColumn: vscode.ViewColumn.Beside, preserveFocus },
      { enableScripts: true, retainContextWhenHidden: true, localResourceRoots: [media, lib] });
    this.panel.iconPath = vscode.Uri.joinPath(media, "carlegid.svg");
    this.ready = false;
    this.panel.webview.html = this.html(this.panel.webview, media, lib);
    this.panel.webview.onDidReceiveMessage((message) => this.onMessage(message).catch((error) => {
      this.post({ type: "notice", level: "error", text: error.message || String(error) });
    }));
    this.panel.onDidDispose(() => {
      this.voice.dispose(); this.panel = null; this.ready = false; this.queue = [];
      this.links.stop();
      clearInterval(this.memoryPoller);
      this.memoryPoller = null;
    });
    // Memory clock of the input box: refreshed while the panel is visible (between refreshes the webview counts down)
    this.memoryPoller = setInterval(() => { if (this.visible) this.refreshMemory(); }, MEMORY_POLL_MS);
    this.links.start();
    return this.panel;
  }

  html(webview, media, lib) {
    const code = nonce();
    const csp = [
      "default-src 'none'",
      `img-src ${webview.cspSource} data: ${this.engineOrigin()}`,
      `style-src ${webview.cspSource}`,
      `script-src 'nonce-${code}'`,
      `font-src ${webview.cspSource}`,
    ].join("; ");
    const uri = (base, name) => webview.asWebviewUri(vscode.Uri.joinPath(base, name));
    const scripts = WEBVIEW_SCRIPTS.map(([folder, name]) =>
      `<script nonce="${code}" src="${uri(folder === "lib" ? lib : media, name)}"></script>`).join("\n");
    return `<!doctype html><html lang="${this.app.language}"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="${csp}">
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="stylesheet" href="${uri(media, "chat.css")}">
<title>CarlEgid</title></head>
<body data-face="${uri(media, "carlegid.svg")}">
<header id="header"></header>
<main id="log" aria-live="polite"></main>
<footer id="bottom">
<div id="activity" class="activity" hidden></div>
<div id="prompt" hidden></div>
<div id="composer"></div>
<div id="agents" class="agents" hidden></div>
</footer>
${scripts}
</body></html>`;
  }

  /**
   * A message for the webview. Until the panel is ready the messages wait in the queue, in their order; snapshot:
   * a message of the panel's own start (init: history, memory clock, active file...), sent at once while it starts,
   * ahead of the events queued meanwhile (they are newer than the snapshot and must be drawn after it).
   */
  post(message, snapshot = false) {
    if (!this.panel) return;
    if (!this.ready && message.type !== "init" && !(snapshot && this.starting)) {
      this.queue.push(message);
      return;
    }
    this.panel.webview.postMessage(message);
  }

  onEngineEvent(event) {
    this.post({ type: "event", event });
    if (event.type === "permission_request" && !this.visible) this.notifyPermission(event);
    if (event.type === "attachment" && event.file && event.file.kind === "plan" && (event.file.status || "pending") === "pending"
        && !this.visible) this.notifyPlan(event.file);
  }

  /** A plan waiting for approval while the panel is hidden: open it, or approve and run at once (a click). */
  async notifyPlan(plan) {
    const t = this.app.t;
    const [open, approve] = [t("Open the panel"), t("Approve and run")];
    const choice = await vscode.window.showInformationMessage(t("CarlEgid's plan is ready for your approval"), open, approve);
    if (choice === open) this.show();
    else if (choice === approve && plan.message_id && plan.id) {
      await this.onMessage({ type: "plan", action: "approve", message: plan.message_id, attachment: plan.id, text: plan.text || "" });
    }
  }

  /**
   * Permission request while the panel is hidden: a notification with explicit choices (dismissing decides nothing).
   * "Allow once" is offered only when the notification shows the WHOLE request: a longer or multi-line one (a serial
   * text, instrument commands, a script) is approved in the panel, where it is shown in full.
   */
  async notifyPermission(event) {
    const t = this.app.t;
    const open = t("Open the panel");
    const deny = t("Deny");
    const allow = t("Allow once");
    const full = String(event.summary || event.tool || "");
    const summary = full.split("\n")[0].slice(0, 200);
    const whole = summary === full.trim() || summary === full;
    const choices = event.destructive || !whole || (event.impact && (event.impact.grants || []).length) ? [open, deny] : [open, allow, deny];
    const choice = await vscode.window.showWarningMessage(t("CarlEgid asks for permission: {summary}", { summary }), ...choices);
    if (!this.app.pendingPermissions.has(event.request_id)) return;          // decided elsewhere in the meantime
    if (choice === open) this.show();
    else if (choice === allow) await this.app.decide(event.request_id, "allow_once");
    else if (choice === deny) await this.app.decide(event.request_id, "deny");
  }

  async models() {
    try {
      const models = ((await this.app.client.request("/api/models")) || []).filter((m) => m && m.name);
      // What the browser's selector shows next to each model (interface/js/components/model_selector.js)
      this.modelInfo = Object.fromEntries(models.map((m) => [m.name, {
        tools: Boolean(m.tools), vision: Boolean(m.vision), thinking: Boolean(m.thinking), tuned: Boolean(m.fine_tuned),
        remote: m.source === "remote" && !m.stays_local, params: String(m.parameter_size || ""), bytes: Number(m.size_bytes) || 0,
        context: Number(m.context_length) || 0,
      }]));
      return ["auto", ...models.map((m) => m.name)];
    } catch (_) {
      this.modelInfo = {};
      return ["auto"];
    }
  }

  async init() {
    this.starting = true;
    try {
      await this.start();
    } finally {
      // The events that arrived while the panel was drawn follow its snapshot, in their order
      this.starting = false;
      if (this.panel) {
        this.ready = true;
        const queued = this.queue;
        this.queue = [];
        for (const message of queued) this.panel.webview.postMessage(message);
      }
    }
  }

  /** The snapshot of a panel that starts: init message, active file, history, memory clock, the running turn. */
  async start() {
    const features = await this.app.client.capabilities().then((c) => c.features).catch(() => []);
    prewarm(this.app, features);                     // the engine may load the next turn's model now (PC-2.4)
    const models = await this.models();
    if (!this.panel) return;                         // closed meanwhile
    this.panel.webview.postMessage({
      type: "init",
      strings: tableFor(this.app.language),
      options: this.app.options(),
      efforts: EFFORTS,
      verificationLevels: VERIFICATION_LEVELS,
      models,
      modelInfo: this.modelInfo || {},
      busy: this.app.busy,
      features,
      conversationId: this.app.conversationId,
      workspace: this.app.workspaceFolder(),
      engineUrl: this.engineOrigin(), fileToken: this.app.session ? this.app.session.current() || "" : "", engineVersion: this.app.engineVersion || "",
    });
    // engines.selector on: the model menu offers the model's engine (asked beside the start, never waited for)
    engineSelectorOn(this.app.client).then((on) => on && this.post({ type: "engineSelector", on }));
    this.postActiveFile();
    await this.loadHistory();
    this.refreshMemory(true);
    if (this.app.busy && this.app.activity) this.post({ type: "event", event: this.app.activity }, true);
    const agents = this.app.agentsEvent();        // the sub-agents running now (a reopened panel shows them too)
    if (this.app.busy && agents) this.post({ type: "event", event: agents }, true);
    for (const event of this.app.pendingPermissions.values()) this.post({ type: "event", event }, true);
  }

  /** True while the panel can draw: ready, or starting (init's own snapshot). */
  get drawing() {
    return Boolean(this.panel && (this.ready || this.starting));
  }

  /**
   * Memory clock: the chat's model loaded (Ollama's own expiry) and the chat warm / cold in its cache, from the
   * engine (read-only: it never loads a model). opened: a chat just shown, its last context fill goes to the ring.
   */
  async refreshMemory(opened = false) {
    if (!this.drawing) return;
    const id = this.app.conversationId;
    if (!id) {
      this.post({ type: "memoryClock", state: null, opened }, true);
      return;
    }
    let state;
    try {
      state = await this.app.client.request(`/api/conversations/${id}/warm-state`);
    } catch (_) {
      return;                                        // the input box keeps the last known state
    }
    if (this.app.conversationId !== id) return;      // another chat was opened meanwhile
    this.post({ type: "memoryClock", state, opened }, true);
  }

  async loadHistory() {
    if (!this.drawing) return;
    const id = this.app.conversationId;
    if (!id) {
      this.post({ type: "history", messages: [], conversationId: null, labels: this.labels || null }, true);   // a new chat: the last ones
      return;
    }
    try {
      const conversation = await this.app.conversation(id);        // its code folder noted: no check at the send
      if (this.app.conversationId !== id) return;          // another chat was opened meanwhile: its own load draws it
      // Tool messages go along: the webview pairs them with the tool calls of the answers (lib/tool_rows.js)
      let messages = (conversation.messages || []).filter((m) => ["user", "assistant", "tool"].includes(m.role))
        .map((m) => ({ id: m.id, role: m.role, content: m.content || "", attachments: m.role === "tool" ? [] : m.attachments || [],
          thinking: m.thinking || "", tool_calls: m.tool_calls || [], tool_call_id: m.tool_call_id || null,
          tool_name: m.tool_name || null, tool_ok: m.tool_ok, model: m.role === "assistant" ? m.model || "" : "",
          created_at: m.created_at || null, stats: (m.stats && m.stats.turn) || null,
          mentions: m.role === "user" ? (m.attachments || []).filter((a) => a && a.kind === "context").map(mentionLabel) : [] }));
      // Plan first and accept edits follow the chat (the web interface may have changed them)
      if (typeof conversation.plan_mode === "boolean" && chatMode(conversation) !== this.app.permissionMode()) {
        const options = await this.app.setOptions(modeOptions(chatMode(conversation)));
        this.post({ type: "options", options }, true);
      }
      // The panel opened while a turn starts: the running turn is shown from the queued events, not twice
      const queuedUser = this.queue.find((message) => message.type === "user" && !message.interjection);
      if (queuedUser) {
        const index = messages.map((m) => m.role === "user" && m.content === queuedUser.text).lastIndexOf(true);
        if (index >= 0) messages = messages.slice(0, index);
      }
      this.post({ type: "history", messages, conversationId: id, title: conversation.title || "", pinned: Boolean(conversation.pinned),
        labels: (this.labels = chatLabels(conversation)) }, true);   // "CarlEgid.SYSTEM:" and the user's (null: none, as before)
    } catch (error) {
      if (error.status === 404) await this.app.setConversation(null);
      else this.post({ type: "notice", level: "error", text: error.message }, true);
    }
  }

  /** One file uploaded to the chat (POST /api/files/upload): {id, name, mime, preview} for the chips of the box. */
  async uploadFile(name, bytes) {
    if (bytes.length > MAX_ATTACHMENT_BYTES) {
      throw new Error(this.app.t("{name} is too large to attach ({size} MB, limit {limit} MB)", {
        name, size: Math.round(bytes.length / 1048576), limit: Math.round(MAX_ATTACHMENT_BYTES / 1048576) }));
    }
    const conversationId = await this.app.ensureConversation();
    const info = await this.app.client.upload("/api/files/upload", "file", bytes, name, { conversation_id: conversationId });
    const mime = String((info && info.mime) || "");
    const preview = mime.startsWith("image/") && !mime.includes("svg") && bytes.length <= MAX_PREVIEW_BYTES
      ? `data:${mime};base64,${Buffer.from(bytes).toString("base64")}` : null;
    return { id: info.id, name: info.name || name, mime, preview };
  }

  /** "+": documents and images chosen in VS Code's file picker, uploaded to the chat for the next message. */
  async attachFiles() {
    const t = this.app.t;
    const root = this.app.workspaceFolder();
    const uris = await vscode.window.showOpenDialog({ canSelectMany: true, openLabel: t("Attach"),
      defaultUri: root ? vscode.Uri.file(root) : undefined, title: t("Add files or images") });
    if (!uris || !uris.length) return;
    const files = [];
    for (const uri of uris.slice(0, MAX_ATTACHMENTS)) {
      try {
        const bytes = await vscode.workspace.fs.readFile(uri);
        files.push(await this.uploadFile(path.basename(uri.fsPath), Buffer.from(bytes)));
      } catch (error) {
        this.post({ type: "notice", level: "error", text: error.message || String(error) });
      }
    }
    if (uris.length > MAX_ATTACHMENTS) {
      this.post({ type: "notice", level: "warning", text: t("Only the first {count} files were attached", { count: MAX_ATTACHMENTS }) });
    }
    if (files.length) this.post({ type: "attached", files });
  }

  /** An image pasted in the box: data URL -> upload; the chip waiting for it is matched by its key. */
  async attachPasted(message) {
    const pattern = message.anyFile ? /^data:([^;,]*)(?:;[^,]*)?;base64,(.*)$/ : /^data:(image\/[\w.+-]+);base64,(.+)$/;
    const match = pattern.exec(String(message.dataUrl || ""));
    try {
      if (!match) throw new Error(this.app.t("The pasted content is not an image"));
      const file = await this.uploadFile(String(message.name || "pasted.png"), Buffer.from(match[2], "base64"));
      this.post({ type: "attached", files: [file], key: message.key });
    } catch (error) {
      this.post({ type: "attached", files: [], key: message.key, failed: true });
      this.post({ type: "notice", level: "error", text: error.message || String(error) });
    }
  }

  /** The file chip of the input box: the active editor's file, when the editor context is shared with CarlEgid. */
  postActiveFile() {
    const editor = vscode.window.activeTextEditor;
    const shared = vscode.workspace.getConfiguration("carlegid").get("shareContext") !== false;
    const document = editor && editor.document;
    if (!shared || !document || document.uri.scheme !== "file") {
      if (editor || !shared) this.post({ type: "activeFile", name: "" }, true);   // the chat tab itself keeps the last file
      return;
    }
    this.post({ type: "activeFile", name: path.basename(document.uri.fsPath), path: document.uri.fsPath }, true);
  }

  /** The engine's address (thumbnails of the images of the chat are loaded from it; CSP allows only this origin). */
  engineOrigin() {
    try {
      return new URL(this.app.client.url("/")).origin;
    } catch (_) {
      return "";
    }
  }

  /** A file of the chat (screenshot, image, document...) opened beside the chat with VS Code's viewer for it. */
  async openAttachment(target) {
    const file = String(target || "");
    if (!file || !fs.existsSync(file)) {
      this.post({ type: "notice", level: "warning", text: this.app.t("File not found: {path}", { path: file }) });
      return;
    }
    const kind = mediaKind(file);
    if (kind) {
      // Audio and MIDI: the text editor cannot show them ("the file is binary"): a small player beside the chat
      const playable = playableFile(file, fs.existsSync);
      if (playable) return this.playAudio(file, playable);
      // A MIDI file without its WAV rendering: the computer's own program (a synthesizer / music app) plays it
      this.post({ type: "notice", level: "info",
        text: this.app.t("No audio rendering next to {name}: opened with the computer's default program", { name: path.basename(file) }) });
      await vscode.env.openExternal(vscode.Uri.file(file));
      return;
    }
    await vscode.commands.executeCommand("vscode.open", vscode.Uri.file(file), { viewColumn: vscode.ViewColumn.Beside, preview: true });
  }

  /**
   * A file named in an answer (`song.wav`): looked up under the workspace folder, then in the folders of the files the
   * chat produced (the webview sends them); audio and MIDI go to the player, the rest to the editor.
   */
  async openNamedFile(message) {
    const folders = Array.isArray(message.folders) ? message.folders.map(String).filter((f) => path.isAbsolute(f)) : [];
    const file = resolveChatFile(message.path, this.app.workspaceFolder(), folders, fs.existsSync);
    if (!file) {
      this.post({ type: "notice", level: "warning", text: this.app.t("File not found: {path}", { path: String(message.path || "") }) });
      return undefined;
    }
    if (mediaKind(file)) return this.openAttachment(file);
    return this.hooks.openFile(file, Number(message.line) || 1);
  }

  /** The player of an audio / MIDI attachment: a webview with one <audio> element (no script). */
  playAudio(file, playable) {
    const folder = vscode.Uri.file(path.dirname(playable));
    const panel = vscode.window.createWebviewPanel("carlegid.audio", path.basename(file), vscode.ViewColumn.Beside,
      { enableScripts: false, localResourceRoots: [folder] });
    const note = playable !== file ? this.app.t("MIDI played through its WAV rendering ({name})", { name: path.basename(playable) }) : "";
    panel.webview.html = playerHtml({ source: panel.webview.asWebviewUri(vscode.Uri.file(playable)).toString(),
      title: path.basename(file), note, cspSource: panel.webview.cspSource, mime: audioType(playable) });
    return panel;
  }

  /** The chat title in the header (the engine names a chat after its first turn). */
  async refreshTitle() {
    const id = this.app.conversationId;
    if (!id || !this.panel || !this.ready) return;
    try {
      const conversation = await this.app.client.request(`/api/conversations/${id}`);
      if (conversation && conversation.title && this.app.conversationId === id) this.post({ type: "title", title: conversation.title });
    } catch (_) { /* engine not reachable: keep the title shown */ }
  }

  /** Past chats for the history menu: the newest first (this workspace's chats are not separated from the others). */
  async conversations() {
    const items = await this.app.client.request("/api/conversations");
    return (items || []).filter((item) => item && item.id && !item.temporary)
      .map((item) => ({ id: item.id, title: item.title || "", updated_at: item.updated_at || item.created_at || "", pinned: Boolean(item.pinned) }))
      .sort((a, b) => String(b.updated_at).localeCompare(String(a.updated_at)));
  }

  /** Files dropped on the input box become @file mentions (relative to the workspace when they live in it). */
  dropText(uris) {
    const root = this.app.workspaceFolder();
    return uris.map((raw) => {
      let file;
      try {
        file = vscode.Uri.parse(raw).scheme === "file" ? vscode.Uri.parse(raw).fsPath : raw;
      } catch (_) {
        file = raw;
      }
      const relative = root && path.resolve(file).startsWith(`${path.resolve(root)}${path.sep}`)
        ? path.relative(root, file).split(path.sep).join("/") : file;
      return formatMention("file", relative);
    }).join(" ");
  }

  /** Microphone button: start / stop the recording; the transcribed text goes into the input box. */
  async toggleVoice(action) {
    if (action === "start") {
      try {
        this.voice.start();
        this.post({ type: "voice", state: "recording" });
      } catch (error) {
        this.post({ type: "voice", state: "idle" });
        this.post({ type: "notice", level: "error", text: error.message || String(error) });
      }
      return;
    }
    if (!this.voice.recording) return;
    this.post({ type: "voice", state: "transcribing" });
    try {
      const text = await this.voice.stop();
      if (text) this.post({ type: "insertText", text });
      else this.post({ type: "notice", level: "warning", text: this.app.t("No words recognised in the recording") });
    } catch (error) {
      this.post({ type: "notice", level: "error", text: error.message || String(error) });
    } finally {
      this.post({ type: "voice", state: "idle" });
    }
  }

  async savePlan(message, fields) {
    const plan = await this.app.client.request(
      `/api/plans/${encodeURIComponent(message.message)}/${encodeURIComponent(message.attachment)}`,
      { method: "PATCH", body: fields });
    this.post({ type: "planUpdated", plan });
    this.app.emit("planUpdated", plan);
    return plan;
  }

  async onMessage(message) {
    switch (message.type) {
      case "ready": return this.init();
      case "send": {
        const text = String(message.text || "").trim();
        if (!text) return undefined;
        const resolved = this.hooks.mentions && !this.app.busy ? await this.hooks.mentions.resolve(text) : { cards: [], missing: [] };
        if (resolved.missing.length) {
          this.post({ type: "notice", level: "warning", text: this.app.t("Not attached (not found or empty): {mentions}", { mentions: resolved.missing.join(", ") }) });
        }
        const files = (message.attachments || []).filter((file) => file && file.id).map((file) => ({ id: String(file.id), name: String(file.name || "") }));
        this.app.send(text, { ...(resolved.cards.length ? { cards: resolved.cards } : {}), ...(files.length ? { files } : {}) });
        return undefined;
      }
      case "attach":
        return this.attachFiles();
      case "pasteImage":
        return this.attachPasted(message);
      case "mentionQuery": {
        const items = this.hooks.mentions ? await this.hooks.mentions.suggest(message.kind, String(message.query || "")) : [];
        this.post({ type: "mentionItems", seq: message.seq, items });
        return undefined;
      }
      case "stop": return this.app.stop();
      case "options": {
        const { planMode, permissionMode, ...rest } = message.options || {};
        const options = await this.app.setOptions(rest);
        if (permissionMode !== undefined && permissionMode !== this.app.permissionMode(options)) await this.app.setPermissionMode(permissionMode);
        else if (permissionMode === undefined && planMode !== undefined && Boolean(planMode) !== options.planMode) await this.app.setPlanMode(Boolean(planMode));
        return undefined;
      }
      case "permission":
        if (!message.request || !message.decision) return undefined;
        await this.app.decide(message.request, message.decision);
        return undefined;
      case "plan": {
        if (message.action === "approve") {
          const plan = await this.savePlan(message, { status: "approved" });
          // During a running turn the approved plan is queued as a new turn (never an interjection)
          this.app.send(plan.text || message.text, { planApproved: true, queue: true });
        } else if (message.action === "save") {
          await this.savePlan(message, { text: message.text, status: "pending" });
        } else if (message.action === "discard") {
          await this.savePlan(message, { status: "discarded" });
        } else if (message.action === "restore") {
          await this.savePlan(message, { status: "pending" });
        } else if (message.action === "exit") {
          await exitPlanMode(this, String(message.mode || "ask"));
        }
        return undefined;
      }
      case "suggestion": return message.text ? this.app.send(String(message.text)) : undefined;
      case "openFile": return this.openNamedFile(message);
      case "openDiff": return this.hooks.openDiff(message.path);
      case "openReview": return this.hooks.openReview();
      case "undoTurn": return this.hooks.undoTurn(Number(message.checkpoint));
      case "openRun": return this.hooks.openRun();
      case "openBrowser": return vscode.commands.executeCommand("carlegid.openInBrowser");
      case "newChat": return vscode.commands.executeCommand("carlegid.newChat");
      case "listConversations":
        this.post({ type: "conversations", items: await this.conversations(), current: this.app.conversationId });
        return undefined;
      case "deleteConversation": return deleteConversation(this, message);
      case "listBookmarks":
        this.post({ type: "conversations", bookmarks: true, current: this.app.conversationId,
          items: (await this.conversations()).filter((item) => item.pinned) });
        return undefined;
      case "bookmark": {
        // The bookmark of a chat is its "pinned" flag (the same pin as the web interface's chat list)
        const id = this.app.conversationId;
        if (!id) {
          this.post({ type: "notice", level: "warning", text: this.app.t("Send a message first: there is no chat to bookmark yet") });
          return undefined;
        }
        const updated = await this.app.client.request(`/api/conversations/${id}`, { method: "PATCH", body: { pinned: Boolean(message.pinned) } });
        this.post({ type: "bookmark", pinned: Boolean(updated && updated.pinned) });
        return undefined;
      }
      case "voice":
        return this.toggleVoice(message.action);
      case "openTool":
        return this.tabs.open(message);
      case "openAttachment":
        return this.openAttachment(message.path);
      case "openCode": {
        // The editor is the canvas of VS Code: the code block opens as an unsaved document beside the chat
        const document = await vscode.workspace.openTextDocument({ content: String(message.text || ""),
          language: /^[\w+#.-]{1,30}$/.test(message.language || "") ? languageId(message.language) : undefined });
        await vscode.window.showTextDocument(document, { viewColumn: vscode.ViewColumn.Beside, preview: false });
        return undefined;
      }
      case "openLink": {
        let url = null;
        try { url = new URL(String(message.url || "")); } catch (_) { url = null; }
        if (url && (url.protocol === "https:" || url.protocol === "http:")) await vscode.env.openExternal(vscode.Uri.parse(url.href));
        return undefined;
      }
      case "openConversation":
        if (this.app.busy) {
          this.post({ type: "notice", level: "warning", text: this.app.t("Wait for CarlEgid to finish answering") });
          return undefined;
        }
        return message.id ? this.app.setConversation(String(message.id)) : undefined;
      case "copy":
        if (message.text) await vscode.env.clipboard.writeText(String(message.text));
        return undefined;
      case "paste":
        this.post({ type: "pasteText", text: await vscode.env.clipboard.readText() });
        return undefined;
      case "dropFiles": {
        const uris = (message.uris || []).map(String).filter(Boolean).slice(0, 20);
        if (uris.length) this.post({ type: "insertText", text: `${this.dropText(uris)} ` });
        return undefined;
      }
      case "chatCommand":   // a "/" command of the webview (src/chat_commands.js: a fixed list, others ignored)
        return this.commands.run(String(message.name || ""), String(message.argument || ""));
      case "queuedMessage": return queuedMessage(this, message);     // "send now" / the bin of a queued message
      case "deleteMessage": return deleteMessage(this, String(message.messageId || ""), message.role === "user");
      case "sideQuestion": return askSideQuestion(this, String(message.question || "").trim());
      case "ollamaPower": return this.ollamaPower(message);
      case "agentsBlock": return agentsBlock(this, message);
      case "agentsAvailable": return require("./chat_message_requests").agentsAvailable(this);   // Agents-L, none at work
      case "webSwitches": return webSwitches(this, message);   // WEB and Agents-W of the box (src/web_switches.js)
      case "remoteControl": return this.remoteControl(message);
      case "remoteControlSetup":
        // The setup (BotFather token, pairing code) lives in the interface (opened in the browser, as the other dialogs)
        return vscode.env.openExternal(vscode.Uri.parse(this.app.interfaceUrl("/#/command/remote")));
      case "command":
        // Only the extension's own commands the webview offers (never an arbitrary id); companion: his face clicked
        if (Object.hasOwn(OWN_COMMANDS, message.name)) return vscode.commands.executeCommand(OWN_COMMANDS[message.name]);
        if (message.name === "compact") return require("./compact").compactChat(this.app);
        return undefined;
      default: return require("../lib/learning_actions").learningMessage(this.app.client, (reply) => this.post(reply), this.app.t, message);
    }
  }

  /** Model pill: state (no "on") or load / unload (/api/ollama/power, owner only), then the memory clock again. */
  async ollamaPower(message) {
    const client = this.app.client;
    try {
      if (typeof message.on !== "boolean") {
        this.post({ type: "ollamaPowerState", state: await client.request("/api/ollama/power") });
        return;
      }
      const answer = await client.request("/api/ollama/power", { method: "POST",
        body: { on: message.on, model: String(message.model || "") } });
      const t = this.app.t.bind(this.app), text = message.on
        ? (answer.loaded_model ? t("Model loaded: {name}", { name: answer.loaded_model }) : (answer.note || t("Ollama did not start")))
        : (answer.note || t("Models unloaded and memory freed"));
      this.post({ type: "ollamaPowerState", state: answer, text, level: (message.on && !answer.loaded_model) ? "warning" : "" });
    } catch (error) {
      this.post({ type: "ollamaPowerState", state: null, text: String(error.message || error), level: "warning" });
    }
    if (typeof message.on === "boolean") this.refreshMemory();
  }

  /** The R button of the remote control: state (no "on" field) or switch (engine /api/channels, owner only). */
  async remoteControl(message) {
    const client = this.app.client;
    const current = async () => {
      const { channels } = await client.request("/api/channels");
      return (channels || []).find((channel) => channel.name === "telegram") || null;
    };
    try {
      if (typeof message.on !== "boolean") {
        this.post({ type: "remoteControlState", state: await current() });
        return;
      }
      const answer = await client.request("/api/channels/telegram/active", { method: "PUT", body: { on: message.on } });
      const t = this.app.t.bind(this.app);
      this.post({ type: "remoteControlState", state: answer, text: answer.enabled ? t("Remote control on") : t("Remote control off") });
    } catch (error) {
      // A refused switch (e.g. Telegram unreachable) keeps the button with its real state; a refused read hides it
      const state = typeof message.on === "boolean" ? await current().catch(() => null) : null;
      this.post({ type: "remoteControlState", state, text: String(error.message || error), level: "warning" });
    }
  }

  dispose() {
    this.voice.dispose();
    this.tabs.dispose();
    this.links.stop();
    for (const subscription of this.subscriptions) subscription.dispose();
    if (this.panel) this.panel.dispose();
  }
}

module.exports = { ChatPanel, EFFORTS, VERIFICATION_LEVELS };

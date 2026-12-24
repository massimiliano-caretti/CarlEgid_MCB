/**
 * State shared by the parts of the extension: engine client, translator, the chat of this workspace, the turn
 * in progress (one at a time) and a small event bus the views subscribe to.
 *
 * Events (app.on(name, handler)):
 *   user         {text, interjection?, queuedId?}  a message was sent (shown at once in the panel); queuedId: one
 *                                           written during a turn and still waiting (its "send now" and its bin)
 *   event        engine SSE event            every event of the answer, in order
 *   turnStart    {options}
 *   turnEnd      {ok, error?}                the stream is over (the engine saved the answer)
 *   conversation {id}                        the chat of the workspace changed (new chat, created)
 *   refreshed    {kind}                      review / problems / tests data reloaded
 *
 * Permission requests are never answered here: the panel (or a notification when the panel is hidden) asks the
 * user, and only the user's click sends a decision.
 */

"use strict";

const vscode = require("vscode");
const { EngineClient } = require("../lib/engine_client");
const { EngineLocator } = require("../lib/engine_detect");
const { createLocalFetch, isLoopback } = require("../lib/local_fetch");
const { LocalKey, keyFile, interfaceAddress, signInCode } = require("../lib/local_proof");
const { Session } = require("../lib/session");
const version = require("../lib/version");
const { translator, chosenLanguage } = require("../lib/l10n");
const { collectContext } = require("./editor_context");
const { EDITOR_MODES, modeOptions, modeOf } = require("../lib/permission_mode");

const CHAT_KEY = "carlegid.conversationId";
const OPTIONS_KEY = "carlegid.turnOptions";
const STOP_GRACE_MS = 8000;
const DEFAULT_MODEL = "qwen3.5:9b";                 // the owner's model (carlegid.model; "auto" = CarlEgid chooses)
const PINNED_KEY = "carlegid.localAuthority";       // the local certificate authority, pinned on first use (public)

/** SecretStorage, or (tests, very old hosts) a memento-backed stand-in. */
function secretsOf(context) {
  if (context.secrets) return context.secrets;
  const store = context.globalState;
  return { get: async (key) => store.get(`secret:${key}`), store: async (key, value) => store.update(`secret:${key}`, value),
    delete: async (key) => store.update(`secret:${key}`, undefined) };
}

function settings() {
  return vscode.workspace.getConfiguration("carlegid");
}

/** carlegid.allowApproveEverything: the mode "Approve everything" is offered in the panel (off by default). */
function approveEverythingAllowed() {
  return settings().get("allowApproveEverything") === true;
}

class CarlEgidApp {
  constructor(context) {
    this.context = context;
    const state = context.globalState;
    this.fetchImpl = createLocalFetch({ getPinned: () => state.get(PINNED_KEY) || null,
      setPinned: (pem) => state.update(PINNED_KEY, pem), caFile: () => settings().get("caFile") || "" });
    this.locator = new EngineLocator({ fetchImpl: (...args) => this.client.fetchImpl(...args), engineSetting: () => settings().get("engineUrl"),
      interfaceSetting: () => settings().get("interfaceUrl") });
    this.session = new Session({ secrets: secretsOf(context), state });
    this.localKey = new LocalKey(keyFile());          // this computer's proof (server.local_owner_proof)
    this.signInPrompt = null;         // the sign-in asked after a 401 (one at a time)
    this.engineVersion = "";          // CarlEgid's version as the engine says it ("" = unknown / an older engine)
    this.client = new EngineClient({
      baseUrl: () => this.locator.engineBase(),
      fetchImpl: this.fetchImpl,
      token: () => this.session.current(),
      localProof: () => (isLoopback(this.locator.engineBase()) ? this.localKey.current() : null),   // SEC-16b
      prepare: () => Promise.all([this.locator.detect(), this.session.load()]),
      onUnreachable: () => this.locator.forget(),
      onUnauthorized: () => this.unauthorized(),
    });
    this.language = chosenLanguage(settings().get("language"), vscode.env.language);   // the panel's and the answers'
    this.t = translator(this.language);
    this.handlers = new Map();
    this.turn = null;                 // {promise, controller, options}
    this.activity = null;             // last activity event of the running turn
    this.activityAt = 0;
    this.agents = null;               // last "agents" event of the running turn (running sub-agents)
    this.agentsAt = 0;
    this.attachments = [];            // cards of the current / last turn (plan view)
    this.pendingPermissions = new Map();
    this.pendingInterjections = [];   // {id, text, conversationId, delivered}: written during the turn, not yet read
    this.queuedSeq = 0;
  }

  // ------------------------------------------------------------------ events
  on(name, handler) {
    if (!this.handlers.has(name)) this.handlers.set(name, new Set());
    this.handlers.get(name).add(handler);
    return { dispose: () => this.handlers.get(name).delete(handler) };
  }

  emit(name, payload) {
    if (this.companionRelay) this.companionRelay.observe(name, payload, this);   // his companion window (companion.js)
    for (const handler of [...(this.handlers.get(name) || [])]) {
      try {
        handler(payload);
      } catch (error) {
        console.error(`CarlEgid: ${name} handler failed`, error);
      }
    }
  }

  // ------------------------------------------------------------------ chat of the workspace
  get conversationId() {
    if (this.separateChat) return this.ownConversation || null;      // a panel of its own (separateSession)
    return this.context.workspaceState.get(CHAT_KEY) || null;
  }

  async setConversation(id) {
    if (!id) this.pendingTitle = null;                // another new chat: the name given to the empty one goes
    await this.rememberConversation(id);
    this.attachments = [];
    this.emit("conversation", { id: id || null });
  }

  /** The chat this session follows: the workspace's one, or the separate panel's own (kept in memory only). */
  async rememberConversation(id) {
    if (this.separateChat) this.ownConversation = id || null;
    else await this.context.workspaceState.update(CHAT_KEY, id || undefined);
  }

  /**
   * One more chat panel in this window (the owner, 2026-11-06: several CarlEgid chats at once, as the Claude Code
   * sessions): the same engine connection, account, settings and options, but its own chat, turn, events and pending
   * permissions. Every method runs on it unchanged (the session inherits them from this app).
   */
  separateSession() {
    const session = Object.create(this);
    Object.assign(session, {
      separateChat: true, ownConversation: null, handlers: new Map(), turn: null, activity: null, activityAt: 0,
      agents: null, agentsAt: 0, attachments: [], pendingPermissions: new Map(), boundFolder: undefined,
    });
    return session;
  }

  workspaceFolder() {
    const editor = vscode.window.activeTextEditor;
    const folder = editor && vscode.workspace.getWorkspaceFolder(editor.document.uri);
    const chosen = folder || (vscode.workspace.workspaceFolders || [])[0];
    return chosen ? chosen.uri.fsPath : "";
  }

  async ensureConversation() {
    const stored = this.conversationId;
    if (stored) {
      await this.bindFolder(stored);
      return stored;
    }
    const title = this.pendingTitle || null;          // "/rename" before the first message (chat_commands.rename)
    const conversation = await this.client.request("/api/conversations", { method: "POST",
      body: { model: this.options().model || null, interlocutor: "carlegid", ...(title ? { title } : {}) } });   // VS Code: CarlEgid.SYSTEM only
    this.pendingTitle = null;
    const folder = this.workspaceFolder();
    const fields = { ...(folder ? { code_folder: folder } : {}), ...(this.options().planMode ? { plan_mode: true } : {}) };
    if (Object.keys(fields).length) {
      await this.client.request(`/api/conversations/${conversation.id}`, { method: "PATCH", body: fields });
    }
    await this.setConversation(conversation.id);
    if (folder) this.boundFolder = { id: conversation.id, folder };
    return conversation.id;
  }

  /** GET of a chat (the panel's history): one that has a code folder already needs no check before its next turn. */
  async conversation(id) {
    const conversation = await this.client.request(`/api/conversations/${id}`);
    const folder = this.workspaceFolder();
    if (folder && conversation && String(conversation.code_folder || "").trim()) this.boundFolder = { id, folder };
    return conversation;
  }

  /**
   * A chat kept from before (or created while no folder was open) may have no code folder: the engine then writes
   * in its private workspace (data/workspace/<id>) instead of the project open in VS Code. Before a turn, a chat
   * without a code folder gets the workspace's one; a folder chosen elsewhere (web interface, open_project) is kept.
   */
  async bindFolder(id) {
    const folder = this.workspaceFolder();
    if (!folder || (this.boundFolder && this.boundFolder.id === id && this.boundFolder.folder === folder)) return;
    try {
      const conversation = await this.client.request(`/api/conversations/${id}`);
      if (conversation && !String(conversation.code_folder || "").trim()) {
        await this.client.request(`/api/conversations/${id}`, { method: "PATCH", body: { code_folder: folder } });
      }
      this.boundFolder = { id, folder };
    } catch (error) {
      if (error && error.status === 404) throw error;   // gone: the caller resets the chat
      console.error("CarlEgid: code folder not bound", error);
    }
  }

  /** Model / effort / verification / plan-first of the next turn (per workspace, chosen in the panel). */
  options() {
    const stored = this.context.workspaceState.get(OPTIONS_KEY) || {};
    // a model chosen in the panel wins; one saved before 0.17.0 only because another option changed does not
    const chosen = stored.modelSet ? stored.model : "";
    return {
      model: chosen || settings().get("model") || DEFAULT_MODEL,
      effort: stored.effort || settings().get("effort") || "auto",
      verification: stored.verification || "",
      planMode: Boolean(stored.planMode),
      acceptEdits: Boolean(stored.acceptEdits) && !stored.planMode,   // permission mode "accept_edits" (setPermissionMode)
      // "Approve everything" only with its own setting (as Claude Code's bypass mode); auto when the engine offers it
      approveEverything: approveEverythingAllowed(),
      fullAccess: Boolean(stored.fullAccess) && !stored.planMode && approveEverythingAllowed(),
      autoMode: Boolean(stored.autoMode) && !stored.planMode,
      playfulWords: settings().get("playfulWords") !== false,     // the activity line's playful word (a setting)
    };
  }

  async setOptions(options) {
    const stored = this.context.workspaceState.get(OPTIONS_KEY) || {};
    const next = { ...stored, ...options, ...(options.model !== undefined ? { modelSet: true } : {}) };
    if (!next.modelSet) delete next.model;
    await this.context.workspaceState.update(OPTIONS_KEY, next);
    return this.options();
  }

  /**
   * Plan mode <-> act mode: the "Plan first" switch of the workspace chat (as in the web interface the engine
   * remembers it with the chat: conversation.plan_mode). Emits "options".
   */
  async setPlanMode(planMode) {
    const options = await this.setOptions({ planMode: Boolean(planMode) });
    if (this.conversationId) {
      await this.client.request(`/api/conversations/${this.conversationId}`, { method: "PATCH", body: { plan_mode: Boolean(planMode) } })
        .catch(() => {});
    }
    this.emit("options", options);
    return options;
  }

  /**
   * The chat's permission mode (engine/security/permissions/permission_modes.py): ask | accept_edits | plan | full |
   * auto (lib/permission_mode.js). The engine remembers it with the chat (PUT /api/permission-modes), except full
   * (chosen with each turn, only with carlegid.allowApproveEverything); an engine that refuses auto (agent.auto_mode
   * off) leaves the chat in ask. Emits "options".
   */
  async setPermissionMode(mode) {
    let chosen = EDITOR_MODES.includes(mode) ? mode : "ask";
    if (chosen === "full" && !approveEverythingAllowed()) chosen = "ask";
    let options = await this.setOptions(modeOptions(chosen));
    if (this.conversationId && chosen !== "full") {
      await this.client.request("/api/permission-modes", { method: "PUT", body: { conversation_id: this.conversationId, mode: chosen } })
        .catch(async (error) => {
          if (chosen === "auto" && error && error.status === 400) options = await this.setOptions(modeOptions("ask"));
        });
    }
    this.emit("options", options);
    return options;
  }

  /** ask | accept_edits | plan | full | auto of these options (the panel's chosen ones by default). */
  permissionMode(options = this.options()) {
    return modeOf(options);
  }

  get busy() {
    return Boolean(this.turn);
  }

  // ------------------------------------------------------------------ turns
  /**
   * Sends a message as a new turn (or, while a turn runs, as a message read at the next safe point).
   * @param {string} text
   * @param {{planApproved?: boolean, verification?: string, effort?: string, planMode?: boolean, reveal?: boolean,
   *          cards?: object[], queue?: boolean, cancelled?: () => boolean, onStart?: () => void}} extra
   *   cards: context blocks of the @ mentions (src/mentions.js)
   *   queue: while a turn runs, wait for it and send this as a NEW turn (never an interjection): "Approve and run",
   *          Testing "Run with CarlEgid". cancelled(): true = drop it before it starts; onStart(): it is starting
   */
  async send(text, extra = {}) {
    if (this.turn && extra.queue) return this.sendQueued(text, extra);
    if (this.turn) return this.interject(text);
    const options = { ...this.options(), ...extra };
    const controller = new AbortController();
    const turn = { controller, options, stopping: false };
    this.turn = turn;
    this.activity = { phase: "queued", elapsed_s: 0 };
    this.activityAt = Date.now();
    this.attachments = [];
    this.emit("user", { text, planApproved: Boolean(options.planApproved), mentions: (options.cards || []).map(mentionLabel),
      files: (options.files || []).map((file) => file.name) });
    this.emit("turnStart", { options });
    turn.promise = this.runTurn(text, options, controller.signal)
      .then(() => this.emit("turnEnd", { ok: true }))
      .catch((error) => {
        if (error && error.name === "AbortError") return this.emit("turnEnd", { ok: true, stopped: true });
        if (/conversation not found|non trovata/i.test(String(error && error.message))) {
          this.setConversation(null).catch((failure) => console.error("CarlEgid: chat not reset", failure));
        }
        this.emit("turnEnd", { ok: false, error: String((error && error.message) || error) });
      })
      .finally(() => {
        this.turn = null;
        this.activity = null;
        this.agents = null;
        this.pendingPermissions.clear();
        this.pendingInterjections = [];             // the engine keeps the unread ones as messages of the chat
      });
    return turn.promise;
  }

  async runTurn(text, options, signal) {
    await this.shareContext();
    const conversationId = await this.ensureConversation();
    const body = {
      conversation_id: conversationId,
      message: text,
      model: options.model && options.model !== "auto" ? options.model : null,
      effort: options.effort || "auto",
      language: this.language,
      computer_access: true,
      // "Approve everything" only when chosen and allowed by carlegid.allowApproveEverything
      full_access: Boolean(options.fullAccess) && !options.planMode && approveEverythingAllowed(),
      plan_mode: Boolean(options.planMode) && !options.planApproved,
      // ask | accept_edits | plan | full | auto (an approved plan runs in the mode under the plan)
      permission_mode: options.planMode && !options.planApproved ? "plan"
        : options.fullAccess && approveEverythingAllowed() ? "full" : options.autoMode ? "auto"
          : options.acceptEdits ? "accept_edits" : "ask",
      plan_approved: Boolean(options.planApproved),
      verification: options.verification || null,
      client: "vscode",                         // the panel has no camera: look_through_camera captures on this computer
    };
    if (Array.isArray(options.cards) && options.cards.length) body.cards = options.cards;
    // Files added with + (uploaded to the chat by the panel): they go with this message, as in the web interface
    if (Array.isArray(options.files) && options.files.length) body.attachment_ids = options.files.map((file) => file.id).filter(Boolean);
    await this.client.streamChat(body, (event) => this.handleEvent(event), signal);
  }

  handleEvent(event) {
    if (!event || typeof event !== "object") return;
    if (event.type === "activity") {
      this.activity = event;
      this.activityAt = Date.now();
    } else if (event.type === "agents") {
      this.agents = Array.isArray(event.agents) && event.agents.length ? event : null;
      this.agentsAt = Date.now();
    } else if (event.type === "conversation" && event.conversation && event.conversation.id
               && event.conversation.id !== this.conversationId) {
      this.rememberConversation(event.conversation.id);
    } else if (event.type === "attachment" && event.file && event.file.kind) {
      const index = this.attachments.findIndex((a) => a.id === event.file.id
        || (a.kind === event.file.kind && ["todos", "requirements"].includes(a.kind)));
      if (index >= 0) this.attachments[index] = event.file; else this.attachments.push(event.file);
    } else if (event.type === "permission_request") {
      this.pendingPermissions.set(event.request_id, event);
    } else if (event.type === "permission_resolved") {
      this.pendingPermissions.delete(event.request_id);
    } else if (event.type === "user_interjection" && event.message
               && !(event.message.attachments || []).some((a) => a && a.kind === "chat_message")) {
      // One of the messages written here was read (in their order): no "send now" or bin for it any more
      const entry = this.pendingInterjections.shift();
      if (entry) {
        entry.delivered = true;
        event = { ...event, queued_id: entry.id };
      }
    }
    this.emit("event", event);
  }

  /**
   * The running sub-agents for a panel opened (or reloaded) during the turn: the last "agents" event, its engine
   * time moved forward by the time since it arrived (the elapsed times stay right). null when none runs.
   */
  agentsEvent() {
    if (!this.agents) return null;
    const now = typeof this.agents.now === "number" ? this.agents.now + (Date.now() - this.agentsAt) / 1000 : undefined;
    return { ...this.agents, now };
  }

  /** Resolves when no turn runs (the current one and any other that started while waiting). Never throws. */
  async whenIdle() {
    while (this.turn) {
      const running = this.turn;
      try { await running.promise; } catch (_) { /* the turn reported its own error */ }
      if (this.turn === running) await new Promise((resolve) => setTimeout(resolve, 0));   // its finally() has not run yet
    }
  }

  /** A queued request (send with queue: true): a new turn once the running one ends, unless cancelled meanwhile. */
  async sendQueued(text, extra) {
    const { queue, cancelled, onStart, ...options } = extra;
    this.emit("event", { type: "status", text: this.t("Queued: it starts as a new turn when the current answer ends") });
    do { await this.whenIdle(); } while (this.turn);   // checked again after resuming: another turn may have started
    if (cancelled && cancelled()) return undefined;
    if (onStart) onStart();
    return this.send(text, options);              // synchronous up to this.turn = ...: no other turn can slip in
  }

  async interject(text) {
    const conversationId = this.conversationId;
    // The first turn of a new chat is still creating it: nothing to interject into yet, so the message waits and
    // becomes the next turn (never lost)
    if (!conversationId) return this.sendQueued(text, {});
    const turn = this.turn;
    // Listed before the request: the engine may read it (user_interjection) before the answer arrives
    const entry = { id: `q${++this.queuedSeq}`, text, conversationId, delivered: false };
    this.pendingInterjections.push(entry);
    const drop = () => { this.pendingInterjections = this.pendingInterjections.filter((item) => item !== entry); };
    let reply;
    try {
      reply = await this.client.request(`/api/chat/${conversationId}/interject`, { method: "POST", body: { message: text } });
    } catch (error) {
      drop();
      this.emit("user", { text, interjection: true });
      this.emit("event", { type: "error", text: error.message });
      return;
    }
    if (!reply || reply.queued !== false) {
      if (!reply || !reply.queued) drop();
      const waiting = this.pendingInterjections.includes(entry) && !entry.delivered;
      this.emit("user", { text, interjection: true, ...(waiting ? { queuedId: entry.id } : {}) });
      return;
    }
    drop();
    // The turn is past its last safe point (queued: false): the message becomes a new turn once it ends,
    // as in the web interface, instead of being lost
    if (turn && turn.promise) {
      try { await turn.promise; } catch (_) { /* the turn reported its own error */ }
    }
    return this.send(text);
  }

  /**
   * Takes back a message still waiting in the turn's queue (POST /api/chat/{id}/interject/withdraw, as the browser's
   * bin and "send now"): its {id, text, conversationId} when the engine still had it, null once a safe point read it
   * (it is part of the answer) or the turn is over.
   */
  async withdrawInterjection(id) {
    const entry = this.pendingInterjections.find((item) => item.id === id);
    if (!entry || entry.delivered) return null;
    let withdrawn = false;
    try {
      ({ withdrawn } = await this.client.request(`/api/chat/${entry.conversationId}/interject/withdraw`,
        { method: "POST", body: { message: entry.text, attachment_ids: [] } }));
    } catch (_) { /* the turn ended meanwhile: the engine kept the message in the chat */ }
    if (withdrawn) this.pendingInterjections = this.pendingInterjections.filter((item) => item !== entry);
    return withdrawn ? entry : null;
  }

  /** Stop: the engine ends the turn (the stream closes by itself); the connection is cut only if it does not. */
  async stop() {
    const turn = this.turn;
    const conversationId = this.conversationId;
    if (!turn || !conversationId) return;
    turn.stopping = true;
    try {
      await this.client.request(`/api/chat/${conversationId}/stop`, { method: "POST" });
    } catch (_) { /* already over */ }
    setTimeout(() => { if (this.turn === turn) turn.controller.abort(); }, STOP_GRACE_MS);
  }

  /** The user's decision on a permission request (only ever called from a click). */
  async decide(requestId, decision) {
    this.pendingPermissions.delete(requestId);
    await this.client.request(`/api/permissions/${encodeURIComponent(requestId)}`, { method: "POST", body: { decision } });
  }

  // ------------------------------------------------------------------ editor context
  /** Sends the editor context (when the setting allows it); false when not shared. Never throws. */
  async shareContext() {
    if (!settings().get("shareContext")) return false;
    try {
      await this.client.request("/api/editor/context", { method: "POST", body: collectContext(this) });
      return true;
    } catch (_) {
      return false;
    }
  }

  interfaceUrl(path = "") {
    return `${this.locator.interfaceBase()}${path}`;
  }

  /**
   * Opens the web interface in the browser at `route` (a hash route: "/c/<id>", "/board", "/command/<name>"; "" =
   * home). Every "open in the browser" of the extension goes through here: with server.local_owner_proof on, the
   * browser of this computer gets a one-time code (lib/local_proof.js interfaceAddress), so it is the owner without an
   * account; otherwise (or on any failure) the plain address, as before.
   */
  async openInterface(route = "") {
    await this.locator.detect().catch(() => {});
    const url = await interfaceAddress({ interfaceBase: this.locator.interfaceBase(), route, ...this.codeAsking() });
    return vscode.env.openExternal(vscode.Uri.parse(url));
  }

  /** A one-time code for a page of the interface opened outside it (the companion window), or null (as openInterface). */
  async localSignInCode() {
    await this.locator.detect().catch(() => {});
    return signInCode(this.codeAsking());
  }

  codeAsking() {
    return { engineBase: this.locator.engineBase(), key: () => this.localKey.current(), isLoopback,
      fetchImpl: (...args) => this.client.fetchImpl(...args) };
  }

  // ------------------------------------------------------------------ sign-in
  /** Asks the user to sign in (username, password, the authenticator code when wanted); the user or null. */
  async signIn() {
    const t = this.t;
    const ask = {
      credentials: async () => {
        const username = await vscode.window.showInputBox({ title: t("Sign in to CarlEgid"), prompt: t("Your CarlEgid username"),
          ignoreFocusOut: true, value: (this.session.user() || {}).username || "" });
        if (!username) return null;
        const password = await vscode.window.showInputBox({ title: t("Sign in to CarlEgid"), prompt: t("Password"),
          password: true, ignoreFocusOut: true });
        return password ? { username: username.trim(), password } : null;
      },
      code: async () => vscode.window.showInputBox({ title: t("Sign in to CarlEgid"),
        prompt: t("The code of your authenticator app"), ignoreFocusOut: true }),
    };
    try {
      const user = await this.session.signIn(this.client, ask);
      if (user) {
        this.client.resetCapabilities();
        vscode.window.showInformationMessage(t("Signed in to CarlEgid as {name}", { name: this.session.label() }));
        this.emit("session", { user });
      }
      return user;
    } catch (error) {
      vscode.window.showErrorMessage(t("CarlEgid sign-in failed: {error}", { error: error.message || String(error) }));
      return null;
    }
  }

  async signOut() {
    await this.session.signOut(this.client);
    this.emit("session", { user: null });
  }

  /** A 401: the token is gone or expired; it is cleared and the sign-in asked (once at a time). */
  async unauthorized() {
    await this.session.clear();
    this.emit("session", { user: null });
    if (!this.signInPrompt) {
      this.signInPrompt = (async () => {
        const choice = await vscode.window.showWarningMessage(this.t("Sign in to CarlEgid to see your chats"),
          this.t("Sign in"));
        if (choice) await this.signIn();
      })().finally(() => { this.signInPrompt = null; });
    }
    return this.signInPrompt;
  }

  /** The engine's version for the status bar and the panel; a warning, once per version, when this extension is
   * older than CarlEgid (lib/version.js; an engine without /api/version shows nothing). */
  async checkVersion() {
    const found = await version.engineVersion(this.client);
    if (found === this.engineVersion) return found;
    this.engineVersion = found;
    this.emit("version", { version: found });
    const warnedKey = "carlegid.versionWarned";
    if (found && version.olderThanEngine(found) && this.context.globalState.get(warnedKey) !== found) {
      await this.context.globalState.update(warnedKey, found);
      vscode.window.showWarningMessage(this.t("The CarlEgid extension ({extension}) is older than CarlEgid ({engine}): update it",
        { extension: version.BUILT_AGAINST, engine: found }));
    }
    return found;
  }

  /** At start: signed out with no chat of one's own visible -> the sign-in is offered (never forced). */
  async offerSignIn() {
    await this.session.load();
    if (this.session.current()) {
      // an expired or revoked session is not refused by the engine: it is read as a guest (GET /api/auth/me ->
      // {user: null}, the chats empty), so it is checked here and cleared
      try {
        const me = await this.client.request("/api/auth/me");
        if (me && me.user) return;
      } catch (_) { return; }                                         // engine down: checked again next start
      await this.session.clear();
      this.emit("session", { user: null });
    }
    try {
      const chats = await this.client.request("/api/conversations");
      if (Array.isArray(chats) && chats.length) return;            // a local engine without accounts
    } catch (_) { /* a 401 asks already */ return; }
    const choice = await vscode.window.showInformationMessage(this.t("Sign in to CarlEgid to see your chats"),
      this.t("Sign in"));
    if (choice) await this.signIn();
  }
}

/** "@file src/app.py" for a context card (shown on the user's message). */
function mentionLabel(card) {
  return `@${card.mention}${card.label ? ` ${card.label}` : ""}`;
}

module.exports = { CarlEgidApp, settings, CHAT_KEY, mentionLabel };

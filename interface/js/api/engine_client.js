// @ts-check
/**
 * HTTP client of the CarlEgid engine. The only place where the interface talks to the engine: all the REST
 * calls and the streaming of the answers (Server-Sent Events via fetch).
 */

import { currentLanguage, tEngine } from "../i18n/index.js";
import { localProofHeaders, withLocalProof } from "./local_session.js";
import { stepUpConfirmed } from "./step_up.js";
import "../utils/sse_stream.js";
export { claimLocalSession } from "./local_session.js";   // SEC-16b: the launcher's one-time code (main.js)
const Sse = globalThis.CarlEgidSse;                // the shared Server-Sent Events parser (utils/sse_stream.js)

const TOKEN_KEY = "carlegid.sessionToken";

/** Error text of a failed response, translated when the engine sent its template (see engine/core/i18n.py). */
async function errorDetail(response) {
  try {
    const body = await response.json();
    if (body.detail) return typeof body.detail === "object" ? String(body.detail.message || response.statusText) : tEngine(String(body.detail), body.detail_key, body.detail_params);
  } catch (_) { /* not JSON */ }
  return response.statusText;
}

/** One parsed Server-Sent Events message (Sse.readStream): its data parsed as JSON and passed to onEvent. */
function dispatchMessage(message, onEvent) {
  if (message.data === null) return;
  // An error while handling an event must not interrupt the reading of the stream
  try { onEvent(JSON.parse(message.data)); } catch (error) { console.error("Unhandled SSE event", error); }
}

export class EngineClient {
  constructor(baseUrl, directUrl = null) {
    this.baseUrl = baseUrl.replace(/\/$/, "");
    this.directUrl = (directUrl || baseUrl).replace(/\/$/, "");   // the engine itself (WebSockets): server.single_address
    try { this.token = localStorage.getItem(TOKEN_KEY); } catch (_) { this.token = null; }
  }

  url(path) { return `${this.baseUrl}${path}`; }

  /** Session token of the user (null = guest); it is remembered in the browser. */
  setToken(token) {
    this.token = token || null;
    try {
      if (this.token) localStorage.setItem(TOKEN_KEY, this.token);
      else localStorage.removeItem(TOKEN_KEY);
    } catch (_) { /* storage not available */ }
  }

  /** The account's token and this computer's local session (local_session.js), each when there is one. */
  authHeaders() { return { ...(this.token ? { Authorization: `Bearer ${this.token}` } : {}), ...localProofHeaders() }; }

  /** Adds the token (and the local session) as parameters (for links opened by the browser, which send no headers). */
  withToken(url) {
    const signed = this.token ? `${url}${url.includes("?") ? "&" : "?"}token=${encodeURIComponent(this.token)}` : url;
    return withLocalProof(signed);
  }

  /**
   * One call to the engine: JSON in (or FormData), the parsed JSON back (the Response itself for other types).
   * @param {string} path
   * @param {{method?: string, body?: any, headers?: Record<string, string>}} [options]
   * @returns {Promise<any>}
   */
  async request(path, { method = "GET", body, headers = {} } = {}) {
    /** @type {{method: string, headers: Record<string, string>, body?: any}} */
    const options = { method, headers: { ...this.authHeaders(), ...headers } };
    if (body instanceof FormData) {
      options.body = body;
    } else if (body !== undefined) {
      options.headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(body);
    }
    const response = await fetch(this.url(path), options);
    if (!response.ok && await stepUpConfirmed(response, this)) return this.request(path, { method, body, headers });   // SR26-06
    if (!response.ok) {
      const error = /** @type {Error & {status?: number}} */ (new Error(await errorDetail(response)));
      error.status = response.status;                     // e.g. 409 from /api/speech/transcribe: model not on disk
      throw error;
    }
    return (response.headers.get("content-type") || "").includes("application/json") ? response.json() : response;
  }

  // ---------------------------------------------------------------- account
  me() { return this.request("/api/auth/me"); }
  login(username, password, code = null) {
    return this.request("/api/auth/login", { method: "POST", body: { username, password, code } });
  }
  register(username, password, displayName, gender = null, inviteCode = null) {
    return this.request("/api/auth/register", { method: "POST", body: { username, password, display_name: displayName, gender, ...(inviteCode ? { invite_code: inviteCode } : {}) } });
  }
  logout() { return this.request("/api/auth/logout", { method: "POST" }); }
  updateProfile(fields) { return this.request("/api/auth/me", { method: "PATCH", body: fields }); }

  // ------------------------------------------- two-step sign-in and devices
  totpSetup() { return this.request("/api/auth/totp/setup", { method: "POST" }); }
  totpEnable(code) { return this.request("/api/auth/totp/enable", { method: "POST", body: { code } }); }
  totpDisable(password) { return this.request("/api/auth/totp/disable", { method: "POST", body: { password } }); }
  sessions() { return this.request("/api/auth/sessions"); }
  revokeSession(id) { return this.request(`/api/auth/sessions/${id}`, { method: "DELETE" }); }
  revokeOtherSessions() { return this.request("/api/auth/sessions/revoke-others", { method: "POST" }); }

  // ---------------------------------------------------------- users (owner)
  users() { return this.request("/api/auth/users"); }
  createUser(fields) { return this.request("/api/auth/users", { method: "POST", body: fields }); }
  updateUser(id, fields) { return this.request(`/api/auth/users/${id}`, { method: "PATCH", body: fields }); }
  deleteUser(id) { return this.request(`/api/auth/users/${id}`, { method: "DELETE" }); }

  // ----------------------------------------------------------------- system
  health() { return this.request("/api/health"); }
  /** The engine's configuration. */
  config() { return this.request("/api/config"); }
  resources() { return this.request("/api/system/resources"); }

  // ----------------------------------------------------------------- models
  models({ check = false } = {}) { return this.request(check ? "/api/models?check=true" : "/api/models"); }
  refreshModels() { return this.request("/api/models/refresh", { method: "POST" }); }
  importModel(name) { return this.request("/api/models/import", { method: "POST", body: { name } }); }

  // ---------------------------------------------------------- conversations
  conversations({ archived = false, search = "", projectId = null } = {}) {
    const params = new URLSearchParams({ archived: String(archived) });
    if (search) params.set("search", search);
    if (projectId) params.set("project_id", projectId);
    return this.request(`/api/conversations?${params}`);
  }
  createConversation(model, { projectId = null, temporary = false, title = null } = {}) {
    return this.request("/api/conversations", { method: "POST", body: { model, project_id: projectId, temporary, title } });
  }
  /** Chat archive: index + hybrid search (filters: q, from, to, project, has, pinned, archived, sort, limit, offset, tz, lang). */
  chatArchive(filters = {}) {
    const params = new URLSearchParams();
    for (const [name, value] of Object.entries(filters)) {
      if (value !== null && value !== undefined && value !== "") params.set(name, String(value));
    }
    return this.request(`/api/conversations/archive?${params}`);
  }
  conversation(id) { return this.request(`/api/conversations/${id}`); }
  /** Memory clock of the chat bar: model expiry, warm/cold chat, last context fill (read-only, never loads a model). */
  warmState(id) { return this.request(`/api/conversations/${id}/warm-state`); }
  updateConversation(id, fields) { return this.request(`/api/conversations/${id}`, { method: "PATCH", body: fields }); }
  checkpoints(id) { return this.request(`/api/conversations/${id}/checkpoints`); }
  // "/context": the last request to the chat's model broken down by part (token estimates)
  contextBreakdown(id) { return this.request(`/api/conversations/${id}/context`); }
  // Fork: a new chat with the history up to the end of the message's turn (the source chat is not changed)
  forkConversation(id, messageId, title = null) {
    return this.request(`/api/conversations/${id}/fork`, { method: "POST", body: { message_id: messageId, title } });
  }
  // "@file:" / "@folder:" of the message box, read from the chat's project folder by the engine (owner only)
  mentionSuggestions(id, kind, query) {
    return this.request(`/api/conversations/${id}/mentions?kind=${encodeURIComponent(kind)}&q=${encodeURIComponent(query || "")}`);
  }
  resolveMentions(id, text) { return this.request(`/api/conversations/${id}/mentions/resolve`, { method: "POST", body: { text } }); }
  gitState(id) { return this.request(`/api/conversations/${id}/git`); }
  setGitSettings(id, settings) {
    return this.request(`/api/conversations/${id}/git/settings`, { method: "PUT", body: settings });
  }
  // Added folders (/add-dir) and the isolated worktree of a chat (engine/api/routes/chat/workspace.py, owner only)
  chatFolders(id) { return this.request(`/api/conversations/${id}/folders`); }
  addChatFolder(id, path) { return this.request(`/api/conversations/${id}/folders`, { method: "POST", body: { path } }); }
  removeChatFolder(id, path) {
    return this.request(`/api/conversations/${id}/folders?path=${encodeURIComponent(path)}`, { method: "DELETE" });
  }
  /**
   * Lines of a project file around a code reference of an answer (`src/app.py:42`); 403 / 404 when refused or missing.
   * @returns {Promise<import("../types/api").CodeExcerpt>}
   */
  codeExcerpt(id, path, line = null, end = null) {
    const query = new URLSearchParams({ path });
    if (line) query.set("line", String(line));
    if (end) query.set("end", String(end));
    return this.request(`/api/conversations/${id}/code?${query}`);
  }
  chatCommands(id) { return this.request(`/api/conversations/${id}/commands`); }   // skills + file commands ("/name")
  worktreeState(id) { return this.request(`/api/conversations/${id}/worktree`); }
  startWorktree(id) { return this.request(`/api/conversations/${id}/worktree`, { method: "POST" }); }
  mergeWorktree(id, close = false) {
    return this.request(`/api/conversations/${id}/worktree/merge`, { method: "POST", body: { confirm: true, close } });
  }
  discardWorktree(id) {
    return this.request(`/api/conversations/${id}/worktree/discard`, { method: "POST", body: { confirm: true } });
  }
  // Remote SSH workspace of a chat (engine/api/routes/chat/remote_workspace.py, owner only)
  restoreCheckpoint(id, checkpointId) {
    return this.request(`/api/conversations/${id}/checkpoints/${checkpointId}/restore`, { method: "POST" });
  }
  // What deleting a chat asks about, and the deletion with the answers (query from delete_chat_dialog.js deletionQuery)
  chatAttachments(id) { return this.request(`/api/conversations/${id}/attached`); }
  deleteConversation(id, query = "") { return this.request(`/api/conversations/${id}${query}`, { method: "DELETE" }); }
  suggestions(id) { return this.request(`/api/conversations/${id}/suggestions`, { method: "POST" }); }
  deleteMessage(id, messageId) { return this.request(`/api/conversations/${id}/messages/${messageId}`, { method: "DELETE" }); }
  selectBranch(id, messageId, position) {
    return this.request(`/api/conversations/${id}/branches/${messageId}`, { method: "POST", body: { position } });
  }
  shareLink(id) { return this.request(`/api/conversations/${id}/share`); }
  createShareLink(id, options) { return this.request(`/api/conversations/${id}/share`, { method: "POST", body: options }); }
  myShareLinks() { return this.request("/api/share-links"); }
  deleteShareLink(id) { return this.request(`/api/conversations/${id}/share`, { method: "DELETE" }); }
  sharedConversation(token) { return this.request(`/api/shared/${encodeURIComponent(token)}`); }
  copySharedConversation(token) { return this.request(`/api/share-links/${encodeURIComponent(token)}/copy`, { method: "POST" }); }
  exportUrl(id, format, query = "") { return this.withToken(this.url(`/api/conversations/${id}/export?format=${format}${query}`)); }
  sendFeedback(messageId, rating, comment) {
    return this.request(`/api/messages/${messageId}/feedback`, { method: "POST", body: { rating, comment } });
  }

  // ------------------------------------------------------------------- chat
  busy(conversationId) { return this.request(`/api/chat/${conversationId}/busy`); }
  stop(conversationId) { return this.request(`/api/chat/${conversationId}/stop`, { method: "POST" }); }
  interject(conversationId, message, attachmentIds = []) {
    return this.request(`/api/chat/${conversationId}/interject`, { method: "POST", body: { message, attachment_ids: attachmentIds } });
  }
  /** A queued message taken back before CarlEgid read it: {withdrawn: false} once read. */
  withdrawInterjection(conversationId, message) {
    return this.request(`/api/chat/${conversationId}/interject/withdraw`, { method: "POST", body: { message, attachment_ids: [] } });
  }
  /** content: the values of the form the dialog showed (an MCP elicitation), else left out. */
  resolvePermission(requestId, decision, content = null) {
    return this.request(`/api/permissions/${requestId}`, { method: "POST", body: content ? { decision, content } : { decision } });
  }

  /**
   * Sends a message and calls onEvent for every event received from the stream.
   * Returns a promise that resolves when the answer ends.
   */
  async streamChat(payload, onEvent, signal) {
    const response = await fetch(this.url("/api/chat"), {
      method: "POST",
      headers: { "Content-Type": "application/json", ...this.authHeaders() },
      // "web": this interface opens the camera itself (look_through_camera); any other client gets an engine photo
      body: JSON.stringify({ client: "web", ...payload }),
      signal,
    });
    await this.readEventStream(response, onEvent);
  }

  /** Reattaches to an answer still in progress on the engine (replays the turn from its start, then live). */
  async resumeStream(conversationId, onEvent, signal) {
    const response = await fetch(this.url(`/api/chat/${conversationId}/stream`), { headers: this.authHeaders(), signal });
    await this.readEventStream(response, onEvent);
  }

  activeChats() { return this.request("/api/chat-active"); }

  // ------------------------------------------------- shared terminal (owner)
  terminalState(conversationId) { return this.request(`/api/chat/${conversationId}/terminal`); }
  terminalStop(conversationId, name) {
    return this.request(`/api/chat/${conversationId}/terminal/stop`, { method: "POST", body: { name } });
  }
  /** The chat's terminals live (terminal_state / terminal_output events) until the signal aborts. */
  async terminalStream(conversationId, onEvent, signal) {
    const response = await fetch(this.url(`/api/chat/${conversationId}/terminal/stream`), { headers: this.authHeaders(), signal });
    await this.readEventStream(response, onEvent);
  }
  /** A command typed by the person: permission events, then terminal_result. */
  async terminalRun(conversationId, command, onEvent, signal) {
    const response = await fetch(this.url(`/api/chat/${conversationId}/terminal/run`), {
      method: "POST", headers: { "Content-Type": "application/json", ...this.authHeaders() },
      body: JSON.stringify({ command }), signal,
    });
    await this.readEventStream(response, onEvent);
  }

  // Crash-safe resume: chats interrupted by a shutdown, and "Dismiss" of the card
  interruptedChats() { return this.request("/api/chat-interrupted"); }
  interrupted(conversationId) { return this.request(`/api/chat/${conversationId}/interrupted`); }
  dismissInterrupted(conversationId) { return this.request(`/api/chat/${conversationId}/interrupted/dismiss`, { method: "POST" }); }

  // ------------------------------------------------------------------ arena
  arena(id) { return this.request(`/api/arena/${encodeURIComponent(id)}`); }
  discardArena(id) { return this.request(`/api/arena/${encodeURIComponent(id)}/discard`, { method: "POST" }); }
  /** Applies an attempt: the answer is an event stream with the usual permission request (see routes_arena.py). */
  applyArena(id, attempt, onEvent) { return this.postEvents(`/api/arena/${encodeURIComponent(id)}/apply`, { attempt }, onEvent); }
  /** Merges the run with the chat's other ready runs (order [] = the engine's): permission, status lines, report. */
  mergeArena(id, order, onEvent) { return this.postEvents(`/api/arena/${encodeURIComponent(id)}/merge`, { order }, onEvent); }
  /** POSTs a JSON body and reads the Server-Sent Events answer. */
  async postEvents(path, body, onEvent) {
    const response = await fetch(this.url(path), {
      method: "POST", headers: { "Content-Type": "application/json", ...this.authHeaders() }, body: JSON.stringify(body),
    });
    await this.readEventStream(response, onEvent);
  }

  /** Reads a Server-Sent Events response and passes every event to onEvent. */
  async readEventStream(response, onEvent) {
    if (!response.ok || !response.body) throw new Error(await errorDetail(response));
    // CRLF / CR line ends, chunks cut anywhere and a last event without its blank line: utils/sse_stream.js
    await Sse.readStream(response.body, (message) => dispatchMessage(message, onEvent));
  }

  // ------------------------------------------------------------------ files
  uploadFile(conversationId, file) {
    const form = new FormData();
    form.append("conversation_id", conversationId);
    form.append("file", file, file.name || "file");
    return this.request("/api/files/upload", { method: "POST", body: form });
  }
  /** Short media player command in a text ("pausa", "louder"), or null: {command: {action, value} | null}. */
  mediaCommand(text) { return this.request("/api/media/command", { method: "POST", body: { text } }); }
  fileUrl(fileInfo, download = false) {
    return this.url(`${fileInfo.url}${download ? "?download=true" : ""}`);
  }

  /** One page of a tabular file (interactive table view). */
  fileTable(fileId, { offset = 0, limit = 100, sort = "", descending = false, search = "", sheet = "" } = {}) {
    const params = new URLSearchParams(/** @type {any} */ ({ offset, limit, descending, search }));
    if (sort) params.set("sort", sort);
    if (sheet) params.set("sheet", sheet);
    return this.request(`/api/files/${fileId}/table?${params}`);
  }
  /** Edits the painted area of an image of the chat; the result is added to the conversation. */
  editImageArea(fileId, instruction, maskBlob, strength = 0.8) {
    const form = new FormData();
    form.append("file_id", fileId);
    form.append("instruction", instruction);
    form.append("strength", String(strength));
    form.append("mask", maskBlob, "mask.png");
    return this.request("/api/images/edit", { method: "POST", body: form });
  }
  /** Continues a video of the chat from its last frame (one prompt per extension): returns the background job. */
  extendVideo(fileId, prompts, options = {}) {
    return this.request("/api/videos/extend", { method: "POST", body: { file_id: fileId, prompts, ...options } });
  }
  /** Adds a soundtrack (music / ambience / narration) to a video of the chat: returns the background job. */
  addAudioToVideo(fileId, options = {}) {
    return this.request("/api/videos/audio", { method: "POST", body: { file_id: fileId, ...options } });
  }
  videoJob(jobId) { return this.request(`/api/videos/jobs/${jobId}`); }
  resumeVideoJob(jobId) { return this.request(`/api/videos/jobs/${jobId}/resume`, { method: "POST" }); }

  // ------------------------------------------------------------------ voice
  /** conversationId: the chat dictated into (its project's symbols and the custom words fix the text). */
  async transcribe(audioBlob, conversationId = null) {
    const form = new FormData();
    form.append("audio", audioBlob, "recording.webm");
    form.append("language", currentLanguage());          // hint for the speech recognition
    if (conversationId) form.append("conversation_id", conversationId);
    return this.request("/api/speech/transcribe", { method: "POST", body: form });
  }
  /** The microphone was pressed: the engine loads its speech model now (P2-6); never fails the dictation. */
  prepareSpeech() { return this.request("/api/speech/prepare", { method: "POST" }).catch(() => null); }
  /** The owner's OK to the one-time download of the speech recognition model (D80): then voice input is offline. */
  downloadSpeechModel() { return this.request("/api/speech/model/download", { method: "POST" }); }
  async synthesize(text, voice, { persona = null, language = null, speed = null, pitch = null, expressiveness = null, conversationId = null, speaker = null } = {}) {
    // conversation_id: the chat read (its "speak slower / faster" override); speaker "carlegid": CarlEgid's own voice whatever the self
    const body = { text, voice, persona, language, speed, pitch, expressiveness, ...(conversationId ? { conversation_id: conversationId } : {}), ...(speaker ? { speaker } : {}) };
    const response = await this.request("/api/speech/synthesize", { method: "POST", body });
    return response.blob();
  }
  /** A voice command for the chat's reading ("slower", "faster", "shorter", "longer", "reset"): the new override. */
  speechOverride(conversationId, command) {
    return this.request("/api/speech/override", { method: "POST", body: { conversation_id: conversationId, command } });
  }

  // ----------------------------------------------------------------- memory
  memories() { return this.request("/api/memory"); }
  createMemory(memory) { return this.request("/api/memory", { method: "POST", body: memory }); }
  updateMemory(id, fields) { return this.request(`/api/memory/${id}`, { method: "PATCH", body: fields }); }
  deleteMemory(id) { return this.request(`/api/memory/${id}`, { method: "DELETE" }); }
  confirmMemory(id) { return this.request(`/api/memory/${id}/confirm`, { method: "POST" }); }
  keepMemory(id) { return this.request(`/api/memory/${id}/review`, { method: "POST" }); }
  memoryChecks(fresh = false) { return this.request(`/api/memory/checks${fresh ? "?fresh=true" : ""}`); }   // SG-8
  ignoreMemoryCheck(id) { return this.request(`/api/memory/${id}/checks/ignore`, { method: "POST" }); }
  proposals(status = "pending") { return this.request(`/api/proposals?status=${encodeURIComponent(status)}`); }   // routes_proposals.py
  // Review of the files changed by a turn (engine/api/routes/files/editor.py; the same API as the IDE extensions)
  editorChanges(id, checkpoint = null) {
    return this.request(`/api/editor/changes/${id}${checkpoint ? `?checkpoint=${checkpoint}` : ""}`);
  }
  acceptChanges(id, body) { return this.request(`/api/editor/changes/${id}/accept`, { method: "POST", body }); }
  rejectChanges(id, body) { return this.request(`/api/editor/changes/${id}/reject`, { method: "POST", body }); }
  trash() { return this.request("/api/trash"); }
  restoreTrash(id) { return this.request(`/api/trash/${encodeURIComponent(id)}/restore`, { method: "POST", body: {} }); }
  emptyTrash() { return this.request("/api/trash/empty", { method: "POST", body: {} }); }
  undoTurn(id, checkpoint) { return this.request(`/api/editor/changes/${id}/undo`, { method: "POST", body: { checkpoint } }); }
  reviewDiff(body) { return this.request("/api/editor/review-diff", { method: "POST", body }); }
  proposal(id) { return this.request(`/api/proposals/${encodeURIComponent(id)}`); }
  confirmProposal(id, text = null) {
    return this.request(`/api/proposals/${encodeURIComponent(id)}/confirm`, { method: "POST", body: { text } });
  }
  dismissProposal(id) { return this.request(`/api/proposals/${encodeURIComponent(id)}/dismiss`, { method: "POST" }); }
  ruleHooks() { return this.request("/api/rule-hooks"); }   // SG-5 rules made checks (routes/knowledge/rule_hooks.py)
  offerRuleHook(memoryId) { return this.request("/api/rule-hooks/offer", { method: "POST", body: { memory_id: memoryId } }); }
  switchRuleHook(id, enabled) { return this.request(`/api/rule-hooks/${encodeURIComponent(id)}`, { method: "PATCH", body: { enabled } }); }
  removeRuleHook(id) { return this.request(`/api/rule-hooks/${encodeURIComponent(id)}`, { method: "DELETE" }); }
  /** The first line of the owner's status line script for a chat: {configured, text, error, interval_s}. */
  statusLine(body) { return this.request("/api/status-line", { method: "POST", body }); }
  /** "Record a workflow into a skill" (owner): state, start, stop (the stop proposes the SKILL.md). */
  workflowRecording(id) { return this.request(`/api/workflow-recording/${encodeURIComponent(id)}`); }
  startWorkflowRecording(id) { return this.request(`/api/workflow-recording/${encodeURIComponent(id)}/start`, { method: "POST" }); }
  stopWorkflowRecording(id, terminalCommands = []) {
    return this.request(`/api/workflow-recording/${encodeURIComponent(id)}/stop`, { method: "POST", body: { terminal_commands: terminalCommands } });
  }
  instructionsLint(conversationId) {
    return this.request(`/api/projects/instructions-lint?conversation_id=${encodeURIComponent(conversationId)}`);
  }
  projectKnowledge(conversationId) {
    return this.request(`/api/projects/knowledge?conversation_id=${encodeURIComponent(conversationId)}`);
  }
  proposeKnowledge(conversationId, model = "") {
    return this.request("/api/projects/knowledge/propose", { method: "POST", body: { conversation_id: conversationId, model } });
  }
  // "/init": a draft CarlEgid.md of the chat's project, as a proposal with its diff (routes_proposals.py)
  proposeInit(conversationId, model = "", file = "carlegid") {
    return this.request("/api/projects/init", { method: "POST", body: { conversation_id: conversationId, model, file } });
  }
  // "To do for you": the user's own to-do list (routes_user_actions.py)
  userActions(status = "open") { return this.request(`/api/user-actions?status=${encodeURIComponent(status)}`); }
  userActionsSummary() { return this.request("/api/user-actions/summary"); }
  userAction(id) { return this.request(`/api/user-actions/${encodeURIComponent(id)}`); }
  createUserAction(item) { return this.request("/api/user-actions", { method: "POST", body: item }); }
  acceptUserAction(id) { return this.request(`/api/user-actions/${encodeURIComponent(id)}/accept`, { method: "POST" }); }
  userActionDone(id) { return this.request(`/api/user-actions/${encodeURIComponent(id)}/done`, { method: "POST" }); }
  dismissUserAction(id) { return this.request(`/api/user-actions/${encodeURIComponent(id)}/dismiss`, { method: "POST" }); }
  reopenUserAction(id) { return this.request(`/api/user-actions/${encodeURIComponent(id)}/reopen`, { method: "POST" }); }
  snoozeUserAction(id, days = 1) {
    return this.request(`/api/user-actions/${encodeURIComponent(id)}/snooze`, { method: "POST", body: { days } });
  }
  instructions() { return this.request("/api/instructions"); }
  saveInstructions(text) { return this.request("/api/instructions", { method: "PUT", body: { text } }); }
  saveWorkingMemory(conversationId, content) {
    return this.request(`/api/conversations/${conversationId}/working-memory`, { method: "PUT", body: { content } });
  }

  // ---------------------------------------------------- calendar and contacts
  calendarEvents(days = 30) { return this.request(`/api/calendar/events?days=${days}`); }
  deleteCalendarEvent(id) { return this.request(`/api/calendar/events/${id}`, { method: "DELETE" }); }
  contacts(query = "") { return this.request(`/api/contacts?q=${encodeURIComponent(query)}`); }
  deleteContact(id) { return this.request(`/api/contacts/${id}`, { method: "DELETE" }); }

  // -------------------------------------------------------- answer versions
  variants(conversationId, messageId) { return this.request(`/api/conversations/${conversationId}/variants/${messageId}`); }
  selectVariant(conversationId, messageId, position) {
    return this.request(`/api/conversations/${conversationId}/variants/${messageId}`, { method: "POST", body: { position } });
  }

  // ---------------------------------------------------------------- projects
  projects() { return this.request("/api/projects"); }
  createProject(project) { return this.request("/api/projects", { method: "POST", body: project }); }
  updateProject(id, fields) { return this.request(`/api/projects/${id}`, { method: "PATCH", body: fields }); }
  deleteProject(id) { return this.request(`/api/projects/${id}`, { method: "DELETE" }); }
  projectMembers(id) { return this.request(`/api/projects/${id}/members`); }
  addProjectMember(id, username) { return this.request(`/api/projects/${id}/members`, { method: "POST", body: { username } }); }
  removeProjectMember(id, memberId) { return this.request(`/api/projects/${id}/members/${memberId}`, { method: "DELETE" }); }

  // ------------------------------------------------ tasks and notifications
  tasks() { return this.request("/api/tasks"); }
  createTask(task) { return this.request("/api/tasks", { method: "POST", body: task }); }
  createBriefing(settings) { return this.request("/api/tasks/briefing", { method: "POST", body: settings }); }
  toggleTask(id, enabled) { return this.request(`/api/tasks/${id}`, { method: "PATCH", body: { enabled } }); }
  deleteTask(id) { return this.request(`/api/tasks/${id}`, { method: "DELETE" }); }
  jobs() { return this.request("/api/jobs"); }
  notifications(unread = false) { return this.request(`/api/notifications?unread=${unread}`); }
  markNotificationsRead(ids = null) { return this.request("/api/notifications/read", { method: "POST", body: { ids } }); }

  // ------------------------------------------- automations (chat -> skill + schedule)
  automationProposal(conversationId) {
    return this.request(`/api/conversations/${conversationId}/automation-proposal`, { method: "POST" });
  }
  createAutomation(automation) { return this.request("/api/automations", { method: "POST", body: automation }); }
  testAutomation(automation) { return this.request("/api/automations/test", { method: "POST", body: automation }); }
  automation(taskId) { return this.request(`/api/automations/${taskId}`); }
  updateAutomation(taskId, automation) { return this.request(`/api/automations/${taskId}`, { method: "PUT", body: automation }); }
  runAutomation(taskId) { return this.request(`/api/automations/${taskId}/run`, { method: "POST" }); }
  deleteAutomation(taskId, deleteSkill) {
    return this.request(`/api/automations/${taskId}?delete_skill=${deleteSkill ? "true" : "false"}`, { method: "DELETE" });
  }

  // -------------------------------------------------------------- documents
  knowledgeSources() { return this.request("/api/knowledge/sources"); }
  addKnowledgeSource(path, collectionId = null) {
    return this.request("/api/knowledge/sources", { method: "POST", body: { path, collection_id: collectionId } });
  }
  mailFolders() { return this.request("/api/knowledge/mail/folders"); }
  addMailSource(folders) { return this.request("/api/knowledge/mail", { method: "POST", body: { folders } }); }
  reindexKnowledgeSource(id) { return this.request(`/api/knowledge/sources/${id}/reindex`, { method: "POST" }); }
  knowledgeSourceReport(id) { return this.request(`/api/knowledge/sources/${id}/report`); }
  updateKnowledgeSource(id, fields) { return this.request(`/api/knowledge/sources/${id}`, { method: "PATCH", body: fields }); }
  updateKnowledgeCollection(id, fields) { return this.request(`/api/knowledge/collections/${id}`, { method: "PATCH", body: fields }); }
  knowledgeCollectionMembers(id) { return this.request(`/api/knowledge/collections/${id}/members`); }
  addKnowledgeCollectionMember(id, username) {
    return this.request(`/api/knowledge/collections/${id}/members`, { method: "POST", body: { username } });
  }
  knowledgeShareCheck(id) { return this.request(`/api/knowledge/collections/${id}/share-check`); }
  setKnowledgeExclusions(id, paths) { return this.request(`/api/knowledge/collections/${id}/exclusions`, { method: "PUT", body: { paths } }); }
  removeKnowledgeCollectionMember(id, userId) {
    return this.request(`/api/knowledge/collections/${id}/members/${userId}`, { method: "DELETE" });
  }
  removeKnowledgeSource(id) { return this.request(`/api/knowledge/sources/${id}`, { method: "DELETE" }); }
  searchKnowledge(query, collectionId = "") {
    const collection = collectionId ? `&collection_id=${encodeURIComponent(collectionId)}` : "";
    return this.request(`/api/knowledge/search?q=${encodeURIComponent(query)}${collection}`);
  }
  knowledgeStatus() { return this.request("/api/knowledge/status"); }
  // Document collections ("Home", "Work", "Papers"...): groups of indexed folders a chat can select
  knowledgeCollections() { return this.request("/api/knowledge/collections"); }
  createKnowledgeCollection(name) { return this.request("/api/knowledge/collections", { method: "POST", body: { name } }); }
  renameKnowledgeCollection(id, name) { return this.request(`/api/knowledge/collections/${id}`, { method: "PATCH", body: { name } }); }
  setKnowledgeCollectionSources(id, sourceIds) {
    return this.request(`/api/knowledge/collections/${id}/sources`, { method: "PUT", body: { source_ids: sourceIds } });
  }
  deleteKnowledgeCollection(id) { return this.request(`/api/knowledge/collections/${id}`, { method: "DELETE" }); }

  // ------------------------------------------------ skills, backups, audit log
  skills() { return this.request("/api/skills"); }
  deleteSkill(id) { return this.request(`/api/skills/${id}`, { method: "DELETE" }); }
  async exportSkillFolder(id) {                          // a learned skill as a portable SKILL.md folder (zip)
    const response = await this.request(`/api/skills/${encodeURIComponent(id)}/export`);
    return response.blob();
  }
  backups() { return this.request("/api/backups"); }
  createBackup() { return this.request("/api/backups", { method: "POST" }); }
  backupEncryption() { return this.request("/api/backups/encryption"); }
  restoreBackup(name) { return this.request(`/api/backups/${encodeURIComponent(name)}/restore`, { method: "POST" }); }
  audit(limit = 150) { return this.request(`/api/audit?limit=${limit}`); }
  mcpServers() { return this.request("/api/mcp/servers"); }
  mcpCatalog() { return this.request("/api/mcp/catalog"); }
  addMcpServer(connector) { return this.request("/api/mcp/servers", { method: "POST", body: connector }); }
  removeMcpServer(name) { return this.request(`/api/mcp/servers/${encodeURIComponent(name)}`, { method: "DELETE" }); }
  enableMcpServer(name, body) { return this.request(`/api/mcp/servers/${encodeURIComponent(name)}/enable`, { method: "POST", body }); }
  startMcpOAuth(name, origin) { return this.request(`/api/mcp/oauth/${encodeURIComponent(name)}/start`, { method: "POST", body: { origin } }); }
  completeMcpOAuth(state, code, error = "") { return this.request("/api/mcp/oauth/complete", { method: "POST", body: { state, code, error } }); }
  signOutMcpOAuth(name) { return this.request(`/api/mcp/oauth/${encodeURIComponent(name)}`, { method: "DELETE" }); }
  packageItems() { return this.request("/api/packages/items"); }
  async exportPackage(body) {
    const response = await this.request("/api/packages/export", { method: "POST", body });
    return response.blob();
  }
  inspectPackage(file) {
    const form = new FormData();
    form.append("file", file);
    return this.request("/api/packages/inspect", { method: "POST", body: form });
  }
  installPackage(reviewId, items) { return this.request("/api/packages/install", { method: "POST", body: { review_id: reviewId, items } }); }
  stats(days = 30, scope = "mine", group = "") {
    const filter = group ? `&group=${encodeURIComponent(group)}` : "";
    return this.request(`/api/stats?days=${days}&scope=${scope}${filter}`);
  }
  usagePrices() { return this.request("/api/stats/prices"); }
  saveUsagePrices(models) { return this.request("/api/stats/prices", { method: "PUT", body: { models } }); }

  // --------------------------------------------------------------- web push
  pushKey() { return this.request("/api/push/key"); }
  pushSubscribe(subscription) { return this.request("/api/push/subscribe", { method: "POST", body: { subscription } }); }
  pushUnsubscribe(endpoint) { return this.request("/api/push/unsubscribe", { method: "POST", body: { endpoint } }); }
  pushTest() { return this.request("/api/push/test", { method: "POST" }); }

  // ---------------------------------------- remote chat channels and remote access (Settings > Integrations)
  channels() { return this.request("/api/channels"); }
  configureChannel(name, secret, options = {}) {
    return this.request(`/api/channels/${encodeURIComponent(name)}/config`, { method: "PUT", body: { secret, options } });
  }
  forgetChannel(name) { return this.request(`/api/channels/${encodeURIComponent(name)}/config`, { method: "DELETE" }); }
  pairChannel(name) { return this.request(`/api/channels/${encodeURIComponent(name)}/pair`, { method: "POST" }); }
  unpairChannel(name) { return this.request(`/api/channels/${encodeURIComponent(name)}/pair`, { method: "DELETE" }); }
  setChannelFollow(name, on) { return this.request(`/api/channels/${encodeURIComponent(name)}/follow`, { method: "PUT", body: { on } }); }
  setChannelActive(name, on) { return this.request(`/api/channels/${encodeURIComponent(name)}/active`, { method: "PUT", body: { on } }); }
  bindChannel(name, conversationId, mirror = null) {
    return this.request(`/api/channels/${encodeURIComponent(name)}/binding`, { method: "PUT", body: { conversation_id: conversationId, mirror } });
  }
  conversationChannels(conversationId) { return this.request(`/api/channels/conversation/${conversationId}`); }
  phoneHandoff(conversationId) { return this.request(`/api/channels/phone/${encodeURIComponent(conversationId)}`); }
  setPhoneHandoff(conversationId, on) {
    return this.request(`/api/channels/phone/${encodeURIComponent(conversationId)}`, { method: on ? "PUT" : "DELETE" });
  }
  remoteAccess() { return this.request("/api/remote"); }
  addRemoteAccessActions() { return this.request("/api/remote/actions", { method: "POST" }); }

  // -------------------------------------------------------------- profiles
  profiles() { return this.request("/api/profiles"); }
  saveProfile(profile) { return this.request("/api/profiles", { method: "POST", body: profile }); }
  deleteProfile(id) { return this.request(`/api/profiles/${id}`, { method: "DELETE" }); }

  // ------------------------------------- library: agents, saved prompts, recipes
  agents(conversationId = null) {
    return this.request(`/api/agents${conversationId ? `?conversation_id=${encodeURIComponent(conversationId)}` : ""}`);
  }
  async exportAgent(name, conversationId = null) {
    const query = conversationId ? `?conversation_id=${encodeURIComponent(conversationId)}` : "";
    const response = await this.request(`/api/agents/${encodeURIComponent(name)}/export${query}`);
    return response.text();
  }
  importAgent(text, overwrite = false) { return this.request("/api/agents/import", { method: "POST", body: { text, overwrite } }); }
  savedPrompts() { return this.request("/api/prompts"); }
  savedPrompt(id) { return this.request(`/api/prompts/${encodeURIComponent(id)}`); }
  createPrompt(prompt) { return this.request("/api/prompts", { method: "POST", body: prompt }); }
  updatePrompt(id, prompt) { return this.request(`/api/prompts/${encodeURIComponent(id)}`, { method: "PUT", body: prompt }); }
  restorePrompt(id, version) { return this.request(`/api/prompts/${encodeURIComponent(id)}/restore`, { method: "POST", body: { version } }); }
  deletePrompt(id) { return this.request(`/api/prompts/${encodeURIComponent(id)}`, { method: "DELETE" }); }
  recipeFiles() { return this.request("/api/recipes"); }
  validateRecipe(recipe) { return this.request("/api/recipes/validate", { method: "POST", body: { recipe } }); }
  startRecipe(body) { return this.request("/api/recipes/start", { method: "POST", body }); }

  // -------------------------------------------------------------- CarlEgid's voice settings and avatar (the default persona)
  personas() { return this.request("/api/personas"); }

  // -------------------------------------------------------------- output styles (how the answers are written)
  outputStyles() { return this.request("/api/output-styles"); }
  saveOutputStyle(style) { return this.request("/api/output-styles", { method: "POST", body: style }); }
  deleteOutputStyle(id) { return this.request(`/api/output-styles/${encodeURIComponent(id)}`, { method: "DELETE" }); }
  tools() { return this.request("/api/tools"); }
}

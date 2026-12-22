/**
 * Chat controller: connects composer, view, engine and voice.
 *
 *  - sending a message and handling the streamed events
 *  - messages written while CarlEgid works (delivered as soon as possible)
 *  - stop, regenerate, retry, continue (edit, rating, versions, delete and fork of a message: chat_message_actions.js)
 *  - new chat / opening a chat from the history (even while a turn is still running)
 *  - microphone, continuous voice conversation, notification when the work is done
 *  - in the voice conversation (both off by default): talking over the reading interrupts it (components/barge_in.js),
 *    "speak slower / faster / shorter" changes the chat's reading instead of being sent (components/voice_commands.js)
 */

import { currentLanguage, t } from "./i18n/index.js";
import { appState } from "./state/app_state.js";
import { FRAMEWORK_ICON } from "./utils/icons.js";
import { withdrawQueued } from "./queued_messages.js";
import { showToast } from "./components/toast.js";
import { conversationMode, modeOf, setMode } from "./components/permission_mode.js";
import { removeResumeCard, showResumeCard } from "./components/resume_card.js";
import { followJob } from "./components/video_actions.js";
import { COMMAND_SYMBOLS, commandLabel, isMediaPreview } from "./components/media_player.js";
import { BargeInMonitor } from "./components/barge_in.js";
import { ChatEventMethods } from "./chat_events.js";
import { ChatVoiceMethods } from "./chat_voice.js";
import { ChatMessageMethods } from "./chat_message_actions.js";

const READING_GAP_MS = 1500;            // pause after a piece read aloud before the barge-in watch is released
// Message sent to the model on behalf of the user: plain English, not translated
const CONTINUE_PROMPT = "Continue from where you stopped.";

export class ChatController {
  constructor({ client, chatView, composer, sidebar, canvas, permissions, voiceInput, voiceOutput, modelSelector }) {
    Object.assign(this, { client, chatView, composer, sidebar, canvas, permissions, voiceInput, voiceOutput, modelSelector });
    this.liveTurn = null;
    // The context ring: a click opens the context usage panel, with "Compact" inside (the owner, 2026-12-22; it
    // compacted at once before): components/context_panel.js, loaded on the first click
    composer?.contextMeter?.setAttribute?.("aria-haspopup", "dialog");
    composer?.contextMeter?.addEventListener?.("click", () => import("./components/context_panel.js").then((m) => {
      this.contextPanel = m;
      m.toggleContextPanel({ client: this.client, anchor: composer.contextMeter, usage: () => this.lastContextUsage });
    }));
    // RG-10: a turn started on the phone in the chat on screen (phone_handoff.js) is followed as after a reload
    globalThis.window?.addEventListener?.("carlegid:turn-elsewhere",
      (event) => this.reattachIfBusy(event.detail?.conversationId, this.openSeq, true));
    // SG-9: the answers of the away return card (away_banner.js) go as the chat's next message
    globalThis.window?.addEventListener?.("carlegid:send", (event) => event.detail?.text && this.send({ text: event.detail.text }));
    this.pendingInterjections = [];
    this.abortController = null;
    this.voiceMode = false;
    this.voiceReplies = null;          // speak_replies: { left: answers still to read aloud | null = until turned off }
    this.speakThisTurn = false;        // speak_replies arrived during this turn: read this answer at the end
    this.bargeIn = new BargeInMonitor(() => this.onBargeIn());   // talking over the reading (voice conversation)
    // The watch runs while CarlEgid speaks: from the first piece read aloud until the reading is over
    voiceOutput?.events?.addEventListener("play", () => this.startBargeIn());
    voiceOutput?.events?.addEventListener("end", () => setTimeout(() => {
      if (!this.voiceOutput.speaking && !appState.get("busy")) this.bargeIn.stop();
    }, READING_GAP_MS));
    this.turnId = 0;
    this.turnErrors = [];
    this.turnStopped = false;
    this.creatingConversation = null;
    this.openSeq = 0;                     // bumped by every chat switch: a slower, older open never wins
    this.lastActivity = null;
    this.statusLine = document.getElementById("status-line");
    this.baseTitle = document.title;
    this.watchCompanionVoice();           // the avatar window's voice switch drives the voice conversation (chat_voice.js)
    // The research plan card's Run / Plan again (research_plan_card.js): a turn that carries the plan (UNS-14)
    globalThis.document?.addEventListener?.("carlegid:research", (event) => this.sendResearch(event.detail || {}));
  }

  sendResearch({ text = "", research = null }) {
    if (appState.get("busy")) { showToast(t("Wait for CarlEgid to finish answering")); return; }
    if (text && research) this.send({ text, research });
  }

  // ------------------------------------------------------------ current chat
  /** title: "New chat with a name..." (the chat is created with it at the first message; no automatic title). */
  async newChat({ title = null } = {}) {
    const seq = ++this.openSeq;
    if (appState.get("busy")) await this.detach();      // the answer in progress continues on the engine
    if (seq !== this.openSeq) return;                   // another chat was opened in the meantime
    this.resetChatState();
    this.composer.setReadOnly(false);
    appState.set({ currentConversationId: null, currentConversation: null, messages: [], pendingChatTitle: title || null });
    history.replaceState(null, "", location.pathname);
    this.chatView.showWelcome();
    this.updateContextMeter(null);
  }

  async openConversation(conversationId) {
    // The chat already followed live: nothing to do (detaching and reattaching would only replay the turn)
    if (appState.get("busy") && conversationId === appState.get("currentConversationId")) return;
    // Every await below is followed by this check: a later click (or new chat) wins, an older reply is dropped
    const seq = ++this.openSeq;
    appState.set({ pendingChatTitle: null });
    if (appState.get("busy")) {
      await this.detach();
      if (seq !== this.openSeq) return;
      showToast(t("CarlEgid keeps working on the other chat: you will find it in the history"));
    }
    try {
      const conversation = await this.client.conversation(conversationId);
      if (seq !== this.openSeq || appState.get("busy")) return;
      this.resetChatState();
      appState.set({ currentConversationId: conversationId, currentConversation: conversation, messages: conversation.messages });
      history.replaceState(null, "", `#/c/${conversationId}`);
      if (conversation.model && this.modelSelector?.isInstalled(conversation.model)) appState.setPreference("model", conversation.model);
      if (conversation.profile) appState.setPreference("profile", conversation.profile);
      setMode(conversationMode(conversation));     // permission mode of this chat (Plan first, Accept edits)
      appState.setPreference("hintsMode", Boolean(conversation.hints_mode));   // "Explain my choices" switch of this chat
      appState.setPreference("documentsOnly", Boolean(conversation.documents_only));   // "Documents only" switch of this chat
      appState.setPreference("knowledgeCollection", conversation.knowledge_collection || "");   // documents it searches
      // A chat of a project also opens the project in the sidebar (and vice versa)
      if ((conversation.project_id || null) !== appState.get("currentProjectId")) {
        appState.set({ currentProjectId: conversation.project_id || null });
        this.sidebar.reload();
      }
      this.chatView.renderMessages(conversation.messages);
      // Chat of another member of a shared project: it can be read, not continued
      this.composer.setReadOnly(Boolean(conversation.read_only),
        conversation.read_only ? t("This chat belongs to another member of the project: you can read it, not continue it.") : "");
      this.reopenLastPreview(conversation.messages);
      this.showInterrupted(conversationId);           // last turn cut by a shutdown: "Continue" card
      this.reattachIfBusy(conversationId, seq);
    } catch (error) {
      if (seq !== this.openSeq) return;
      showToast(t("Chat not available: {error}", { error: error.message }), { error: true });
    }
  }

  /** State tied to the single chat: composer, canvas tabs, "Approve all" (fullAccess). */
  resetChatState() {
    this.composer.reset();
    this.canvas.reset();
    appState.setPreference("fullAccess", false);
    appState.setPreference("planMode", false);       // per chat: restored from the chat when it is opened
    appState.setPreference("acceptEdits", false);    // per chat as well (permission mode)
    appState.setPreference("autoMode", false);       // per chat as well (permission mode auto)
    appState.setPreference("hintsMode", false);      // per chat as well
    appState.setPreference("documentsOnly", false);  // per chat as well
    appState.setPreference("knowledgeCollection", "");   // document collection: per chat ("" = all documents)
  }

  /**
   * An answer may still be in progress on the engine (page reloaded, chat reopened from the history):
   * the interface reconnects and replays the turn from its start, then follows it live (with Stop, permissions, etc.).
   * `redraw`: the turn's history is drawn again (a message written elsewhere, e.g. on the phone, is not on screen yet).
   */
  async reattachIfBusy(conversationId, seq = this.openSeq, redraw = false) {
    try {
      const { busy } = await this.client.busy(conversationId);
      if (!busy) return;
    } catch (_) {
      return;
    }
    // Another chat opened meanwhile, or a turn already followed (e.g. a message sent right away): no second stream
    if (seq !== this.openSeq || appState.get("currentConversationId") !== conversationId || appState.get("busy")) return;
    this.beginTurn({ isNewConversation: false, rerenderOnHistory: redraw });
    // Followed again (the chat reopened while CarlEgid answers): read like a turn sent here (17/11: never read before)
    this.speechStreaming = this.readsAloud();
    if (this.speechStreaming) this.voiceOutput.beginStream();
    this.setStatus(t("CarlEgid is still working on this chat..."));
    this.activeRun = this.runStream((signal, onEvent) => this.client.resumeStream(conversationId, onEvent, signal));
    await this.activeRun;
  }

  /** True when the answer followed now is read while it arrives: "read aloud" on, the voice conversation, or the
   *  avatar window shown (its speaker green: aloud; grey: on its lips). */
  readsAloud() {
    return Boolean(appState.get("preferences").autoSpeak || this.voiceMode || this.voiceOutput.silent || this.voiceOutput.aloud);
  }

  /** Common state at the start of a turn followed live (new or resumed). */
  beginTurn({ isNewConversation, rerenderOnHistory }) {
    this.turnId += 1;
    this.turnErrors = [];
    this.turnStopped = false;
    this.turnStartedAt = Date.now();
    this.isNewConversation = isNewConversation;
    this.rerenderOnHistory = rerenderOnHistory;
    this.liveTurn = null;
    this.lastActivity = null;
    this.speechStreaming = false;
    this.turnPatch = null;
    this.setBusy(true);
  }

  /** Follows a stream of events until the end of the turn (or until detaching). */
  async runStream(start) {
    const turnId = this.turnId;
    // Never two streams at once: the one still followed (if any) is let go before the new one starts
    if (this.abortController) this.abortController.abort();
    const controller = new AbortController();
    this.abortController = controller;
    // Events of a stream that was let go are ignored (they would land in the chat now on screen)
    const onEvent = (event) => { if (!controller.signal.aborted && this.turnId === turnId) this.handleEvent(event); };
    try {
      await start(controller.signal, onEvent);
    } catch (error) {
      if (error.name !== "AbortError" && this.turnId === turnId) {
        this.turnErrors.push(error.message);
        showToast(t("Error: {error}", { error: error.message }), { error: true });
      }
    } finally {
      if (this.abortController === controller) this.abortController = null;
      await this.finishTurn(turnId);
    }
  }

  /** Stops following the answer in progress WITHOUT stopping it: the engine continues, and it can be reattached later. */
  async detach() {
    if (!this.abortController) return;
    this.detaching = true;
    this.abortController.abort();
    try { await this.activeRun; } finally { this.detaching = false; }
  }

  /** Reopens in the panel the last preview shown after the last user message. */
  reopenLastPreview(messages) {
    const lastUserIndex = messages.map((m) => m.role).lastIndexOf("user");
    const previews = messages.slice(lastUserIndex + 1)
      .flatMap((m) => m.attachments || [])
      // Videos and music are left alone: the media player keeps playing what it plays across chat switches
      .filter((attachment) => attachment.kind === "preview" && !isMediaPreview(attachment));
    if (previews.length) this.canvas.openPreview(previews[previews.length - 1]);
    else this.canvas.close();
  }

  /** Creates the conversation if it does not exist yet (needed to upload attachments); one creation at a time. */
  ensureConversation() {
    const current = appState.get("currentConversationId");
    if (current) return Promise.resolve(current);
    if (!this.creatingConversation) {
      const seq = this.openSeq;
      this.creatingConversation = this.client.createConversation(this.currentModel(), {
        projectId: appState.get("currentProjectId"), temporary: appState.get("temporaryChat"),
        title: appState.get("pendingChatTitle"),
      })
        .then((conversation) => {
          // The user opened another chat (or a new one) while this one was being created: it must not take its place
          if (seq !== this.openSeq || appState.get("currentConversationId")) {
            throw new Error(t("Another chat was opened while this one was being created"));
          }
          appState.set({ currentConversationId: conversation.id, currentConversation: conversation, pendingChatTitle: null });
          history.replaceState(null, "", `#/c/${conversation.id}`);
          return conversation.id;
        })
        .finally(() => { this.creatingConversation = null; });
    }
    return this.creatingConversation;
  }

  currentModel() {
    return this.modelSelector?.currentModelName() || appState.get("preferences").model || appState.get("config")?.default_model;
  }

  // ------------------------------------------------------------ sending
  async send({ text = "", attachments = [], cards = [], editMessageId = null, regenerate = false, planApproved = false, resume = false, turnKind = null, research = null }) {
    // Camera mode on: the current frame goes with the message, typed or spoken (components/camera_mode.js)
    if (this.cameraAttach && !regenerate && !editMessageId && !planApproved && !resume && text !== CONTINUE_PROMPT) attachments = await this.cameraAttach(text, attachments);
    // A shared location cannot join a turn in progress: the message waits for the end of the answer
    if (cards.length && appState.get("busy") && !regenerate && !editMessageId) await this.waitUntilIdle();
    if (appState.get("busy")) {
      if (regenerate || editMessageId) {
        showToast(t("Wait for the answer to finish or stop it with Stop"));
        return;
      }
      // Player open: a short command ("pausa", "louder") is executed now instead of waiting for the answer
      if (!attachments.length && await this.instantMediaCommand(text)) return;
      return this.interject(text, attachments);
    }
    const isNewConversation = !appState.get("currentConversationId");
    const preferences = appState.get("preferences");
    const payload = {
      conversation_id: appState.get("currentConversationId"),
      message: text,
      attachment_ids: attachments.map((a) => a.id),
      cards,                                         // a shared location (validated by the engine)
      model: this.currentModel(),
      think: false,                      // reasoning is decided by the effort level
      effort: preferences.effort || "auto",
      language: currentLanguage(),
      profile: preferences.profile,
      // how the answers are written; the default style is not sent (the request stays as it always was)
      ...(preferences.outputStyle && preferences.outputStyle !== "default" ? { output_style: preferences.outputStyle } : {}),
      // "Preserve reasoning" (chat options): sent only when on, the request stays as it always was otherwise
      ...(preferences.preserveReasoning ? { preserve_reasoning: true } : {}),
      voice_mode: this.voiceMode || Boolean(this.voiceReplies),                   // voice conversation: the engine asks for a spoken style
      media_state: this.mediaPlayer?.snapshot() || null,   // media player next to the chat: what it plays, where
      ...(this.composer.artifactChip?.fields() || {}),   // the artifact open beside the chat (artifact_chat_chip.js)
      computer_access: preferences.computerAccess,
      full_access: preferences.fullAccess,
      plan_mode: Boolean(preferences.planMode),      // "Plan first": explore read-only, answer with a plan to approve
      permission_mode: modeOf(preferences),          // ask | accept_edits | plan | full | auto (components/permission_mode.js)
      plan_approved: planApproved,                   // carrying out an approved plan: plan mode off for this turn
      hints: Boolean(preferences.hintsMode),         // "Explain my choices": occasional hints in the answers
      documents_only: Boolean(preferences.documentsOnly),   // "Documents only": answers from the documents, not-found enforced
      verification: preferences.verificationLevel || null,   // coding: verification level (Settings > Programming)
      knowledge_collection: preferences.knowledgeCollection || "",   // documents the chat searches ("" = all)
      // "Try N approaches" (composer): one message runs as an Arena; never for a regeneration or an edit
      arena_attempts: regenerate || editMessageId || resume ? 0 : (this.composer.arenaControl?.take() || 0),
      regenerate,
      edit_message_id: editMessageId,
      project_id: appState.get("currentProjectId"),
      temporary: appState.get("temporaryChat"),
      resume,                                        // Continue after an interrupted turn (crash-safe resume)
      // "Redo as coding" (thumbs down on a Conversation turn): sent only then, the request stays as it was otherwise
      ...(turnKind ? { turn_kind: turnKind } : {}),
      // A deep research with its plan to review ("/research", the plan card): sent only then (UNS-14)
      ...(research ? { research } : {}),
    };
    this.beginTurn({ isNewConversation, rerenderOnHistory: Boolean(regenerate || editMessageId) });
    removeResumeCard(this.chatView.column);          // a new turn (or "continue") replaces the interrupted one
    // Voice on: the answer is read aloud while it is written, sentence by sentence
    this.speakThisTurn = false;
    this.speechStreaming = this.readsAloud() || this.takeVoiceReply();
    if (this.speechStreaming) this.voiceOutput.beginStream();
    if (!this.rerenderOnHistory) this.preparePatch(this.chatView.appendUserTurn({ content: text, attachments: [...attachments, ...cards] }));
    this.activeRun = this.runStream((signal, onEvent) => this.client.streamChat(payload, onEvent, signal));
    await this.activeRun;
  }

  /** A short player command typed or spoken while CarlEgid works (engine table: /api/media/command). */
  async instantMediaCommand(text) {
    if (!this.mediaPlayer?.active || !text || text.trim().split(/\s+/).length > 6) return false;
    try {
      const { command } = await this.client.mediaCommand(text);
      if (!command || !this.mediaPlayer.command(command.action, command.value)) return false;
      showToast(`${COMMAND_SYMBOLS[command.action] || ""} ${commandLabel(command.action, command.value)}`.trim());
      return true;
    } catch (_) {
      return false;
    }
  }

  /** Message written while CarlEgid works: it is queued and read at the first useful point. */
  async interject(text, attachments) {
    const conversationId = appState.get("currentConversationId");
    const entry = { text, attachments };
    entry.view = this.chatView.appendUserTurn({ content: text, attachments }, {
      pending: true,
      queued: { onWithdraw: () => this.withdrawQueued(conversationId, entry, false),
        onSendNow: () => this.withdrawQueued(conversationId, entry, true) },
    });
    const view = entry.view;
    this.pendingInterjections.push(entry);     // before the request: the delivery event may arrive at once
    try {
      const { queued } = await this.client.interject(conversationId, text, attachments.map((a) => a.id));
      if (queued) return;
    } catch (_) { /* the turn ended in the meantime */ }
    this.pendingInterjections = this.pendingInterjections.filter((item) => item !== entry);
    view.root.remove();
    await this.waitUntilIdle();
    // Another chat was opened meanwhile: the message belongs to the chat it was written in, never to this one
    if (appState.get("currentConversationId") !== conversationId) {
      this.composer.setText(text);
      showToast(t("A message written during the work was not delivered: it is back in the input box"));
      return;
    }
    await this.send({ text, attachments });
  }

  /** The bin (now = false) or "send now" (now = true) of a queued message (queued_messages.js). */
  withdrawQueued(conversationId, entry, now) { return withdrawQueued(this, conversationId, entry, now); }

  waitUntilIdle() {
    return new Promise((resolve) => {
      const check = () => (appState.get("busy") ? setTimeout(check, 200) : resolve());
      check();
    });
  }

  async stop() {
    const conversationId = appState.get("currentConversationId");
    this.turnStopped = true;
    this.permissions.dismissAll();
    this.bargeIn.stop();
    this.voiceOutput.stop();
    if (conversationId) {
      try { await this.client.stop(conversationId); } catch (_) { /* already stopped */ }
    }
    if (this.abortController) this.abortController.abort();
  }

  /** @param {{turnKind?: string}} options  turnKind "coding": "Redo as coding" of a Conversation turn */
  regenerate({ turnKind = null } = {}) {
    this.send({ regenerate: true, turnKind });
  }

  /** "Approve and run" on a plan card: the approved plan becomes the task of a normal turn. */
  async approvePlan(text) {
    if (appState.get("busy")) {
      showToast(t("Wait for the answer to finish or stop it with Stop"));
      return;
    }
    await this.send({ text, planApproved: true });
  }

  continueAnswer() {
    this.send({ text: CONTINUE_PROMPT });
  }

  /** Crash-safe resume: "Continue" on the card of an interrupted turn (the engine restores its options). */
  continueInterrupted() {
    removeResumeCard(this.chatView.column);
    this.send({ text: t("Continue"), resume: true });
  }

  /** Card "CarlEgid was interrupted..." at the end of the chat if its last turn was cut by a shutdown. */
  async showInterrupted(conversationId) {
    let info = null;
    try {
      ({ interrupted: info } = await this.client.interrupted(conversationId));
    } catch (_) {
      return;
    }
    if (appState.get("currentConversationId") !== conversationId || appState.get("busy")) return;
    showResumeCard(this.chatView.column, info, {
      onContinue: () => this.continueInterrupted(),
      onDismiss: async () => {
        removeResumeCard(this.chatView.column);
        try { await this.client.dismissInterrupted(conversationId); } catch (_) { /* already gone */ }
        this.sidebar.reload();
      },
      // An interrupted video job: resumed from its first missing step; its progress shows on the button
      onResumeJob: async (job, button) => {
        try {
          await this.client.resumeVideoJob(job.id);
        } catch (error) {
          showToast(error.message, { error: true });
          button.disabled = false;
          return;
        }
        followJob(this.client, job.id, (text) => { button.textContent = text || button.textContent; },
          () => { removeResumeCard(this.chatView.column); this.reloadConversation(conversationId); });
      },
    });
    if (info) this.chatView.scrollToBottom(true);
  }

  /** The stream broke (engine stopped?): when the engine is back, redraw the chat and offer to continue. */
  watchForInterruption(conversationId, attempt = 0) {
    clearTimeout(this.interruptionTimer);
    this.interruptionTimer = setTimeout(async () => {
      if (appState.get("currentConversationId") !== conversationId || appState.get("busy")) return;
      try {
        const { interrupted } = await this.client.interrupted(conversationId);
        if (!interrupted) return;
        await this.reloadConversation(conversationId);
        await this.showInterrupted(conversationId);
        this.sidebar.reload();
      } catch (_) {
        if (attempt < 60) this.watchForInterruption(conversationId, attempt + 1);    // engine still restarting
      }
    }, attempt ? 5000 : 1500);
  }

  /** Follow-up suggestions for the answer just given (generated by the engine after the turn, without delaying it). */
  async showSuggestions(conversationId, turnId) {
    try {
      const { suggestions } = await this.client.suggestions(conversationId);
      const stillHere = this.turnId === turnId && !appState.get("busy") && appState.get("currentConversationId") === conversationId;
      if (suggestions.length && stillHere) this.chatView.showSuggestions(suggestions);
    } catch (_) { /* suggestions are optional */ }
  }

  /**
   * "/rename": the open chat takes the new name at once (the same rename API as the chat archive); before the first
   * message there is no chat yet, so the name is kept for it (as "/new <name>" does).
   */
  async renameConversation(name) {
    const title = String(name || "").split(/\s+/).filter(Boolean).join(" ").slice(0, 120);
    if (!title) return;
    const conversationId = appState.get("currentConversationId");
    if (!conversationId) {
      appState.set({ pendingChatTitle: title });
      showToast(t("The chat will be called \"{name}\"", { name: title }));
      return;
    }
    try {
      const updated = await this.client.updateConversation(conversationId, { title });
      if (appState.get("currentConversationId") === conversationId) {
        appState.set({ currentConversation: { ...(appState.get("currentConversation") || {}), ...updated } });
      }
      this.sidebar.updateTitle(conversationId, updated?.title || title);
      showToast(t("Chat renamed: {name}", { name: title }));
    } catch (error) {
      showToast(error.message, { error: true });
    }
  }

  /** Redraws the chat from the saved history (keeping the errors of the turn just finished). */
  async reloadConversation(conversationId, turnId = this.turnId, patch = null) {
    try {
      const conversation = await this.client.conversation(conversationId);
      if (this.turnId !== turnId || appState.get("currentConversationId") !== conversationId) return;
      appState.set({ currentConversation: conversation, messages: conversation.messages });
      // After a plain turn only the turn is redrawn (same result as a full redraw, without rebuilding the whole chat)
      const tail = this.turnTail(conversation.messages, patch);
      if (tail) this.chatView.renderMessages(tail, { errors: this.turnErrors, replaceFrom: patch.node });
      else this.chatView.renderMessages(conversation.messages, { errors: this.turnErrors });
    } catch (_) { /* the streamed view stays */ }
  }

  /** Indicator of how much context (memory of the conversation) is in use. */
  updateContextMeter(usage) {
    // The measured event after a call keeps the split, model and reserve of the estimate just before it (same request)
    const before = usage?.measured && !usage.breakdown ? this.lastContextUsage : null;
    if (before?.breakdown) usage = { ...usage, breakdown: before.breakdown, model: before.model, reserve: before.reserve };
    this.lastContextUsage = usage?.window ? usage : null;      // the agents map's root card shows it (AGM-1)
    appState.set({ contextUsage: this.lastContextUsage });       // the status segments of the mods read it (RG-9)
    this.contextPanel?.updateContextPanel();                     // the open panel follows the turn
    const meter = this.composer.contextMeter;
    if (!meter) return;
    meter.hidden = false;                   // always in the row (the owner, 2026-11-16, evening)
    if (!usage?.window) {                   // nothing measured yet (a new chat, an unknown model): an empty bar
      meter.style.setProperty("--pct", "0");
      meter.querySelector(".context-pct").textContent = "0%";
      meter.classList.toggle("high", false);
      meter.title = t("Context in use: not measured yet (it appears after the first answer)");
      return;
    }
    const percent = Math.min(100, Math.round((usage.used / usage.window) * 100));
    meter.style.setProperty("--pct", String(percent));            // the ring's fill (composer_plus.css)
    meter.querySelector(".context-pct").textContent = `${percent}%`;
    meter.classList.toggle("high", percent >= 75);
    meter.title = t(
      "Context in use: about {used} of {window} tokens ({percent}%). Beyond the limit, the older part of the chat is summarised automatically.",
      { used: usage.used, window: usage.window, percent },
    );
    // Virtual context: what left the window is archived and recalled when needed (said in the tooltip only: the ring
    // shows nothing but its percentage, the owner 2026-11-16)
    if (usage.archived_items) {
      meter.title += "\n" + t("{count} earlier items (about {tokens} tokens) are archived: CarlEgid recalls them when they are needed.",
        { count: usage.archived_items, tokens: usage.archived_tokens });
    }
    meter.title += "\n" + t("Click for the details and to compact the conversation");
  }

  setBusy(busy) {
    appState.set({ busy });
    const base = document.title.replace(/^⏳ /, "") || this.baseTitle;   // the tab's name as it is now (his name)
    document.title = busy ? `⏳ ${base}` : base;
  }

  setStatus(text) {
    this.statusLine.hidden = !text;
    if (text) this.statusLine.querySelector(".status-text").textContent = text;
  }

  /** System notification when the tab is not in the foreground (if the user allowed it). */
  notify(title, body) {
    if (!document.hidden || !("Notification" in window)) return;
    if (Notification.permission === "granted") {
      // Through the service worker when there is one (phones accept only that); otherwise a page notification
      const conversationId = appState.get("currentConversationId");
      const options = { body, icon: FRAMEWORK_ICON, tag: conversationId || "carlegid", data: { conversationId } };
      const fallback = () => { try { new Notification(title, options); } catch (_) { /* not allowed here */ } };
      if ("serviceWorker" in navigator && navigator.serviceWorker.controller) {
        navigator.serviceWorker.ready.then((registration) => registration.showNotification(title, options)).catch(fallback);
      } else {
        fallback();
      }
    } else if (Notification.permission === "default") {
      Notification.requestPermission();
    }
  }
}

// The turn events, the voice and the actions on a message live in their own modules: their methods become ChatController's own
for (const part of [ChatEventMethods, ChatVoiceMethods, ChatMessageMethods]) {
  for (const [name, descriptor] of Object.entries(Object.getOwnPropertyDescriptors(part.prototype))) {
    if (name !== "constructor") Object.defineProperty(ChatController.prototype, name, descriptor);
  }
}

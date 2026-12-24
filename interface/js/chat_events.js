// @ts-check
/**
 * Chat controller, the events of a turn streamed by the engine (part of ChatController: chat_controller.js copies
 * these methods onto its prototype): handleEvent and the end of a turn (finishTurn), the interjections delivered
 * meanwhile, the canvas opened by itself and the patch of the history.
 */

import { t, tEngine } from "./i18n/index.js";
import { appState } from "./state/app_state.js";
import { showToast } from "./components/toast.js";
import { announce, firstSentence } from "./utils/announce.js";
import { adoptStartingMode } from "./components/permission_mode.js";
import { offerPlanExit } from "./components/plan_blocked.js";
import { showLearnedToast } from "./components/memory_panel.js";
import { showArtifactAttachment, showArtifactCard } from "./components/artifact_card.js";
import { observeArtifactWriting } from "./components/artifact_writing.js";

const NOTIFY_AFTER_MS = 20000;          // end-of-work notification only for long turns
const TITLE_REFRESH_MS = [5000, 20000];   // after a provisional title: reload the history to show the final one

/**
 * The ChatController these methods run on (chat_controller.js copies them onto its prototype): its own members are
 * not typed yet, so `this` is the controller with any member; the events are (types/stream_events.d.ts, generated).
 * @typedef {ChatEventMethods & Record<string, any>} ChatHost
 * @typedef {import("./types/stream_events").ChatStreamEvent} ChatStreamEvent
 */
export class ChatEventMethods {
  // ------------------------------------------------------------ events from the engine
  /**
   * @this {ChatHost}
   * @param {ChatStreamEvent} event
   */
  handleEvent(event) {
    // Components that follow the chat events without being part of the turn view (the status line and its items)
    for (const observer of this.eventObservers || []) {
      try { observer(event); } catch (_) { /* an observer must never break the chat */ }
    }
    observeArtifactWriting(event, this.client);     // the panel's "Writing the artifact…" state (artifact turns)
    switch (event.type) {
      case "conversation":
        if (appState.get("currentConversationId") !== event.conversation.id) {
          appState.set({ currentConversationId: event.conversation.id, currentConversation: event.conversation });
          history.replaceState(null, "", `#/c/${event.conversation.id}`);
          adoptStartingMode(event.conversation);       // a new chat of a permission profile starts in its mode
        }
        break;
      case "resume": {
        // Reattaching: the chat is redrawn up to the start of the turn, then the events rebuild it
        const saved = appState.get("messages") || [];
        const before = event.after_seq == null ? saved : saved.filter((m) => m.seq <= event.after_seq);
        this.chatView.renderMessages(before, { pendingAnswer: true });
        this.liveTurn = null;
        break;
      }
      case "history": {
        // A plain new message: the engine sends only that message ("partial"), the rest is already here
        let messages = event.messages;
        if (event.partial) {
          const kept = event.after_seq == null ? [] : (appState.get("messages") || []).filter((m) => m.seq <= event.after_seq);
          messages = [...kept, ...event.messages];
          if (this.turnPatch) Object.assign(this.turnPatch, { afterSeq: event.after_seq, keptIds: kept.map((m) => m.id) });
        } else {
          this.turnPatch = null;
        }
        // after "edit" or "regenerate" the saved history has changed: redraw it
        if (this.rerenderOnHistory) {
          this.chatView.renderMessages(messages);
          this.rerenderOnHistory = false;
          // A turn view created before the redraw (e.g. the "queued" activity line) is no longer on screen:
          // the next events go into a new one, and the activity line is carried over
          if (this.liveTurn) {
            this.liveTurn.finishActivity();
            this.liveTurn = null;
            if (this.activityActive && this.lastActivity) this.ensureLiveTurn().setActivity(this.lastActivity, () => this.stop());
          }
        }
        appState.set({ messages });
        // a new chat appears in the history as soon as the first message is saved
        if (this.isNewConversation) {
          this.isNewConversation = false;
          this.sidebar.reload();
        }
        break;
      }
      case "context_usage":
        this.updateContextMeter(event);
        break;
      case "activity":
        // Live activity line (phase, time, tokens, context); "done" turns it into the footer of the answer
        this.activityActive = event.phase !== "done";
        this.lastActivity = event;
        if (event.phase === "done" && !this.liveTurn) break;
        this.ensureLiveTurn().setActivity(event, () => this.stop());
        break;
      case "agents":
        // Running sub-agents: "● 2 agents running" under the input box (the whole list in every event)
        this.agentsBadge?.update(event);
        break;
      case "message_start":
        this.ensureLiveTurn().startSegment(event.model);
        break;
      case "thinking":
        this.ensureLiveTurn().appendThinking(event.text);
        this.scrollSoon();
        break;
      case "token":
        this.ensureLiveTurn().appendToken(event.text);
        if (this.speechStreaming) this.voiceOutput.pushText(event.text);
        this.scrollSoon();
        break;
      case "message_withdrawn":
        // The engine dropped the answer being written (a copy of the previous answer): it is written again
        this.ensureLiveTurn().withdrawSegment();
        this.withdrawnMessageId = event.id;
        if (this.speechStreaming) this.voiceOutput.withdraw();   // what of it is not read yet is never read
        break;
      case "message_end": {
        if (event.message?.id && event.message.id === this.withdrawnMessageId) break;   // its segment is gone
        const turn = this.ensureLiveTurn();
        turn.applyMessageStats(event.message);          // "Thought for 12 s · 830 tokens"
        this.autoOpenCanvas(turn.finishSegment());
        if (this.speechStreaming) this.voiceOutput.flushStream();
        this.chatView.scrollToBottom();
        break;
      }
      case "tool_call":
        this.ensureLiveTurn().addToolCall({ ...event, live: true });
        // CarlEgid's browser at work: the browser pane (UNS-26), loaded on the chat's first browser step
        if (event.name === "browser") import("./components/browser_pane.js").then((m) => m.onBrowserStep(this.client)).catch(() => {});
        // The live activity line already names the running tool: the status line would repeat it
        if (!this.activityActive) this.setStatus(event.agent
          ? t("Tool: {name} (agent {agent})", { name: event.name, agent: event.agent })
          : t("Tool: {name}", { name: event.name }));
        this.chatView.scrollToBottom();
        break;
      case "tool_result":
        this.ensureLiveTurn().setToolResult(event);
        showArtifactCard(this.liveTurn, event, { live: true });   // artifact_publish: the card, the panel opens
        if (event.attachments?.some((file) => file?.kind === "sandbox")) {     // which sandbox ran it (PC-3.1)
          const turn = this.liveTurn;
          import("./components/sandbox_badge.js").then((m) => m.showSandboxBadge(turn, event)).catch(() => {});
        }
        if (event.blocked === "plan_mode") offerPlanExit(this, this.liveTurn);   // "Plan first" refused a change
        break;
      case "preview":
        // Videos and music go to the media player (once: a reconnection replays the events of the turn)
        if (!this.mediaPlayer?.handlePreviewEvent(event.preview)) this.canvas.openPreview(event.preview);
        break;
      case "media":                                       // media_control / instant player command
        this.mediaPlayer?.handleEvent(event);
        break;
      case "attachment":
        this.ensureLiveTurn().addAttachment(event.file);
        showArtifactAttachment(this.liveTurn, event.file, { live: true });   // a card of an artifact: artifact_card.js
        if (event.file?.kind === "camera_request") this.onCameraRequest?.(event.file);   // look_through_camera
        if (event.file?.kind === "voice_replies") this.setVoiceReplies(event.file);       // speak_replies
        this.chatView.scrollToBottom();
        break;
      case "permission_request":
        event.summary = tEngine(event.summary, event.summary_key, event.summary_params);
        event.warning = event.warning ? tEngine(event.warning, event.warning_key, event.warning_params) : "";
        this.permissions.show(event);
        this.setStatus(t("Waiting for your permission..."));
        this.notify(t("{assistant} asks for permission"), event.summary?.slice(0, 120) || event.tool);
        break;
      case "permission_resolved":
        this.permissions.dismiss(event.request_id);
        break;
      case "memory_learned":                              // a correction of the user became a feedback rule
        showLearnedToast(this.client, event);
        break;
      case "status":
        this.setStatus(tEngine(event.text, event.key, event.params));
        break;
      case "user_interjection":
        this.onInterjectionDelivered(event.message);
        break;
      case "title":
        this.sidebar.updateTitle(event.conversation_id, event.title);
        // provisional title: the engine writes the final one after the answer, the history picks it up shortly
        if (event.provisional) TITLE_REFRESH_MS.forEach((delay) => setTimeout(() => this.sidebar.reload(), delay));
        break;
      case "error": {
        const message = tEngine(event.text, event.key, event.params);
        this.turnErrors.push(message);
        this.ensureLiveTurn().showError(message);
        break;
      }
      default:
        break;
    }
  }

  /**
   * Follows the answer at most once per frame (text events can arrive faster than the screen refreshes).
   * @this {ChatHost}
   */
  scrollSoon() {
    if (this.scrollFrame) return;
    // Decided now: in a background tab frames are paused while the text keeps growing
    const stick = this.chatView.isNearBottom();
    this.scrollFrame = requestAnimationFrame(() => {
      this.scrollFrame = null;
      this.chatView.scrollToBottom(stick);
    });
  }

  /** @this {ChatHost} */
  ensureLiveTurn() {
    if (!this.liveTurn) this.liveTurn = this.chatView.appendAssistantTurn();
    return this.liveTurn;
  }

  /**
   * The engine has taken in a message written during the work: show it as received.
   * @this {ChatHost}
   */
  onInterjectionDelivered(message) {
    // A message from another chat is not one of the messages written here: those stay queued
    const fromChat = (message.attachments || []).some((attachment) => attachment.kind === "chat_message");
    const pending = fromChat ? null : this.pendingInterjections.shift();
    if (pending) pending.view.root.remove();
    if (this.liveTurn) {
      this.liveTurn.finishSegment();
      this.liveTurn.finishActivity();     // the activity line moves to the answer that follows the message
    }
    this.chatView.appendUserTurn(message);
    this.liveTurn = null;     // the next answer goes in a new turn, below the message
  }

  /** @this {ChatHost} */
  autoOpenCanvas(blocks) {
    const threshold = appState.get("config")?.auto_open_canvas_min_lines || 20;
    const longest = (blocks || []).reduce((best, block) =>
      (block.code.split("\n").length > (best?.code.split("\n").length || 0) ? block : best), null);
    if (longest && longest.code.split("\n").length >= threshold) this.canvas.open(longest.code, longest.language);
  }

  /**
   * A plain message sent below a fully drawn chat: at the end of the turn only the turn itself is redrawn
   * (see reloadConversation). Not when the last answer shows errors or interactive cards (plan, arena).
   * @this {ChatHost}
   */
  preparePatch(userView) {
    const previous = this.chatView.lastAssistantTurn;
    const clean = previous && previous.root.isConnected && userView.root.previousElementSibling === previous.root
      && !previous.root.querySelector(".error-box, .plan-card, .arena-card");
    this.turnPatch = clean ? { node: userView.root, previous, afterSeq: undefined, keptIds: null } : null;
  }

  /**
   * The messages of the turn just finished, when the rest of the chat on screen is still exactly the saved one.
   * @this {ChatHost}
   */
  turnTail(messages, patch) {
    if (!patch || !patch.keptIds || !patch.node.isConnected || patch.node.previousElementSibling !== patch.previous.root) return null;
    if (this.chatView.lastAssistantTurn !== patch.previous) return null;
    const start = messages.findIndex((m) => m.seq > patch.afterSeq);
    if (start <= 0 || messages[start].role !== "user") return null;
    const before = messages.slice(0, start);
    if (before.length !== patch.keptIds.length || before.some((m, i) => m.id !== patch.keptIds[i])) return null;
    return messages.slice(start);
  }

  /**
   * End of the turn: redraws from the saved history, then releases the "working" state.
   * @this {ChatHost}
   */
  async finishTurn(turnId) {
    if (this.turnId !== turnId) return;     // a stream let go for a newer turn: the newer turn owns the state
    const patch = this.turnPatch;
    this.turnPatch = null;
    this.permissions.dismissAll();          // no permission dialog may stay stuck
    this.setStatus(null);
    this.activityActive = false;
    this.agentsBadge?.clear();              // the turn is over (or no longer followed): no agent line left
    const undelivered = this.pendingInterjections;
    this.pendingInterjections = [];
    undelivered.forEach((item) => item.view.root.remove());
    if (this.detaching) {
      // Only detached (chat switched): the turn continues on the engine, no redraw
      if (this.liveTurn) this.liveTurn.finishActivity();
      this.liveTurn = null;
      this.setBusy(false);
      this.sidebar.reload();
      return;
    }
    if (undelivered.length) {
      // the messages written during the work and not delivered go back to the input box, they are not lost
      this.composer.setText(undelivered.map((item) => item.text).join("\n\n"));
      showToast(t("A message written during the work was not delivered: it is back in the input box"));
    }
    const finishedTurn = this.liveTurn;
    if (finishedTurn) finishedTurn.finishActivity();
    this.liveTurn = null;
    const conversationId = appState.get("currentConversationId");
    if (conversationId) await this.reloadConversation(conversationId, turnId, patch);
    if (this.turnId !== turnId) return;     // another turn has already started: touch nothing
    this.setBusy(false);
    this.sidebar.reload();
    if (conversationId && this.turnErrors.length && !this.turnStopped) this.watchForInterruption(conversationId);

    // a screen reader hears that the answer arrived, and how it starts (the chat itself is not a live region)
    if (finishedTurn && !this.turnStopped) {
      const start = firstSentence(finishedTurn.fullText());
      announce(start ? t("CarlEgid answered: {text}", { text: start }) : t("CarlEgid answered"));
    } else if (this.turnStopped) announce(t("Answer stopped"));
    const elapsed = Date.now() - (this.turnStartedAt || Date.now());
    if (elapsed > NOTIFY_AFTER_MS && !this.turnStopped) this.notify(t("{assistant} has finished"), finishedTurn?.fullText().slice(0, 120) || "");
    const preferences = appState.get("preferences");
    if (conversationId && preferences.followUps && !this.turnStopped && !this.turnErrors.length) this.showSuggestions(conversationId, turnId);
    if (this.speechStreaming && !this.turnStopped) {
      await this.voiceOutput.endStream();              // the answer was read while it arrived: wait for the last sentences
    } else if ((preferences.autoSpeak || this.voiceMode || this.speakThisTurn) && finishedTurn && !this.turnStopped) {
      await this.speak(finishedTurn.fullText());
    }
    // The reading is over: the microphone goes to the listening (a turn started meanwhile owns the watch now)
    if (this.turnId === turnId) this.bargeIn.stop();
    if (this.voiceMode && !this.turnStopped) this.listenAndSend();
  }
}

/**
 * Chat controller, the voice (part of ChatController: chat_controller.js copies these methods onto its prototype):
 * answers read aloud (speak_replies), microphone and voice notes, the wake word, the continuous voice conversation,
 * talking over the reading (barge-in) and the spoken commands ("speak slower").
 */

import { t } from "./i18n/index.js";
import { appState } from "./state/app_state.js";
import { showToast } from "./components/toast.js";

export class ChatVoiceMethods {
  /** speak_replies card (live only): answers read aloud for the next `count` turns, or until turned off. */
  setVoiceReplies(card) {
    if (card.enabled === false) {
      this.voiceReplies = null;
      this.speakThisTurn = false;
      return;
    }
    const count = Number(card.count);
    this.voiceReplies = { left: Number.isFinite(count) && count > 0 ? count : null };
    if (!this.speechStreaming) this.speakThisTurn = true;   // the answer that switched the voice on is read too
  }

  /** At the start of a turn: true when this answer must be read aloud (one of the requested answers is used). */
  takeVoiceReply() {
    if (!this.voiceReplies) return false;
    if (this.voiceReplies.left !== null) {
      this.voiceReplies.left -= 1;
      if (this.voiceReplies.left <= 0) this.voiceReplies = null;
    }
    return true;
  }

  // ------------------------------------------------------------ voice
  async speak(text) {
    try {
      await this.voiceOutput.speak(text);
    } catch (error) {
      showToast(t("Reading aloud failed: {error}", { error: error.message }), { error: true });
    }
  }

  /** "Read aloud" button: if it is already reading, it stops. */
  toggleSpeak(text) {
    if (this.voiceOutput.speaking) this.voiceOutput.stop();
    else this.speak(text);
  }

  /** Microphone button: dictates the text into the input box (or stops the recording). */
  async toggleMicrophone() {
    if (this.voiceInput.recording || this.voiceInput.starting) {
      this.voiceInput.stop();
      return;
    }
    if (this.voiceInput.silent) return showToast(t("The avatar's microphone is off: CarlEgid does not listen (turn it on in the avatar's window to talk)"));
    try {
      this.voiceOutput.stop();
      this.composer.setMicState(true);
      this.setStatus(t("I am listening... (click the microphone again to finish)"));
      const text = await this.voiceInput.listen({ autoStop: false });
      if (text) this.composer.setText(`${this.composer.textarea.value} ${text}`.trim());
    } catch (error) {
      showToast(t("Microphone not available: {error}", { error: error.message }), { error: true });
    } finally {
      this.composer.setMicState(false);
      if (!appState.get("busy")) this.setStatus(null);
    }
  }

  /** Voice note: records until the button is pressed again, transcribes it (CarlEgid's speech-to-text) and sends it. */
  async recordVoiceNote() {
    if (this.voiceInput.recording || this.voiceInput.starting) {
      this.voiceInput.stop();
      return;
    }
    if (this.voiceInput.silent) return showToast(t("The avatar's microphone is off: CarlEgid does not listen (turn it on in the avatar's window to talk)"));
    try {
      this.voiceOutput.stop();
      this.composer.setVoiceNoteState(true);
      this.setStatus(t("Recording a voice note... (press the button again to send it)"));
      const text = await this.voiceInput.listen({ autoStop: false });
      if (text) await this.send({ text });
      else if (!this.voiceInput.discard) showToast(t("I could not understand the voice note."));   // not when thrown away
    } catch (error) {
      showToast(t("Microphone not available: {error}", { error: error.message }), { error: true });
    } finally {
      this.composer.setVoiceNoteState(false);
      if (!appState.get("busy")) this.setStatus(null);
    }
  }

  /**
   * Wake word spoken: interrupts the reading in progress (barge-in),
   * listens to the request and sends it (if CarlEgid is working, it is delivered as soon as possible).
   */
  async onWakeWord(listener) {
    if (this.voiceInput.recording || this.voiceInput.starting) return;
    this.bargeIn.stop();
    this.voiceOutput.stop();
    listener.pause();
    try {
      this.composer.setMicState(true);
      this.setStatus(t("Go ahead, I am listening..."));
      const text = await this.voiceInput.listen({ autoStop: true });
      if (text && !(await this.voiceCommand(text))) await this.send({ text });
    } catch (error) {
      showToast(t("Microphone not available: {error}", { error: error.message }), { error: true });
    } finally {
      this.composer.setMicState(false);
      if (!appState.get("busy")) this.setStatus(null);
      listener.resume();
    }
  }

  /**
   * The composer's voice conversation button: the whole conversation, so both avatar switches follow it (owner,
   * 2026-11-12): on = its speaker and microphone green; off while its window is open = both grey.
   */
  toggleVoiceMode() {
    const on = !this.voiceMode;
    const preferences = appState.get("preferences");
    const both = on || preferences.companion;
    this.setVoiceMode(on);
    if (both && preferences.companionSpeaker !== on) appState.setPreference("companionSpeaker", on);
    if (both && preferences.companionMic !== on) appState.setPreference("companionMic", on);
  }

  /**
   * Voice conversation: listens, sends, the answer comes (aloud or on the avatar's lips: its speaker switch), listens again.
   * It is the avatar's microphone switch's listening (owner, 2026-11-16): on turns it green, off turns it grey.
   */
  setVoiceMode(on) {
    if (on === this.voiceMode) return;
    this.voiceMode = on;                                  // before the switch changes: watchCompanionVoice sees it
    if (on && !appState.get("preferences").companionMic) appState.setPreference("companionMic", true);
    this.composer.setVoiceModeState(on);
    appState.set({ voiceMode: on });                      // the companion appears during the voice conversation
    if (on) {
      showToast(t("Voice conversation on: go ahead and speak"));
      if (!appState.get("busy")) this.listenAndSend();
    } else {
      this.bargeIn.stop();
      this.voiceInput.cancel();                           // ended: what was being said is never sent
      // The avatar window open: only the listening ends (its microphone grey), the answer under way still reaches it,
      // aloud or on its lips as its speaker says (17/11: its microphone turned off while CarlEgid thought silenced the
      // whole answer, lips included). Without the window the reading ends with the conversation, as before.
      if (!appState.get("preferences").companion) this.voiceOutput.stop();
    }
  }

  /**
   * The avatar's microphone switch drives the voice conversation (owner, 2026-11-16, independent of its speaker): its window
   * open with the microphone green starts it (also at page load), the microphone turned grey ends it. Only on a
   * change, so a microphone that fails never makes it retry in a loop.
   */
  watchCompanionVoice() {
    let before = null;
    const follow = () => {
      const preferences = appState.get("preferences");
      const wanted = Boolean(preferences.companion && preferences.companionMic && appState.get("config"));
      if (wanted === before) return;
      before = wanted;
      if (wanted) this.setVoiceMode(true);
      else if (!preferences.companionMic) this.setVoiceMode(false);
    };
    appState.on("preferences", follow);
    appState.on("config", follow);
    appState.on("voiceRequest", () => this.setVoiceMode(true));     // the avatar's microphone pressed green again
  }

  async listenAndSend() {
    if (!this.voiceMode || this.voiceInput.recording || this.voiceInput.starting) return;
    try {
      this.composer.setMicState(true);
      this.setStatus(t("I am listening..."));
      const text = await this.voiceInput.listen({ autoStop: true });
      this.composer.setMicState(false);
      this.setStatus(null);
      if (!this.voiceMode) return;
      if (text && await this.voiceCommand(text)) this.listenAndSend();     // "speak slower": applied, listen again
      else if (text) await this.send({ text });
      else this.listenAndSend();
    } catch (error) {
      const silent = this.voiceInput.silent;                   // read before the window's state changes below
      this.composer.setMicState(false);
      this.voiceMode = false;
      this.composer.setVoiceModeState(false);
      appState.set({ voiceMode: false });
      if (!silent) {                                           // the avatar's microphone turned off: it simply ends
        showToast(t("Microphone not available: {error}", { error: error.message }), { error: true });
        if (appState.get("preferences").companionMic) appState.setPreference("companionMic", false);   // grey: press again
      }
    }
  }

  /** Voice conversation with "interrupt by voice" on: a light microphone watch while the answer is read aloud. */
  startBargeIn() {
    const preferences = appState.get("preferences");
    if (!this.voiceMode || !["reading", "turn"].includes(preferences.voiceInterrupt)) return;
    if (this.voiceInput.recording || this.voiceInput.starting) return;     // already listening
    this.bargeIn.start({ headphones: Boolean(preferences.voiceHeadphones) });
  }

  /** The user talked over the reading: it stops (with "turn" the answer too) and CarlEgid listens. */
  async onBargeIn() {
    if (!this.voiceMode) return;
    this.voiceOutput.stop();
    if (appState.get("preferences").voiceInterrupt === "turn" && appState.get("busy")) await this.stop();
    this.listenAndSend();
  }

  /**
   * A transcribed voice message that is a speech command ("speak slower", "parla più breve"...): applied to the chat
   * and true (it is not sent as a message). False for a normal message, or with voice commands turned off.
   */
  async voiceCommand(text) {
    if (!appState.get("preferences").voiceCommands) return false;
    // Loaded on the first spoken message with voice commands on (its phrases in every language stay off the first load)
    const { parseSpeechCommand, parseTurnCommand } = await import("./components/voice_commands.js");
    const turnCommand = parseTurnCommand(text);              // "stop", "continue", "fammi vedere il diff"
    if (turnCommand) {
      await this.applyTurnCommand(turnCommand);
      return true;
    }
    const command = parseSpeechCommand(text);
    if (!command) return false;
    await this.applySpeechCommand(command);
    return true;
  }

  /** A spoken turn command, mapped to the existing actions: the Stop button, Continue, the changes panel. */
  async applyTurnCommand(command) {
    if (command === "stop") {
      if (appState.get("busy")) await this.stop();
      showToast(t("Stopped"));
    } else if (command === "continue") {
      if (appState.get("busy")) showToast(t("Still working: say \"stop\" to stop"));
      else this.continueAnswer();
    } else if (command === "diff") {
      document.dispatchEvent(new CustomEvent("carlegid:open-changes"));
    }
  }

  /** Changes the reading of this chat ("slower", "faster", "shorter", "longer", "reset") with a visible confirmation. */
  async applySpeechCommand(command) {
    try {
      const conversationId = await this.ensureConversation();
      const { speech_override: override } = await this.client.speechOverride(conversationId, command);
      const speed = (override?.speed || 1).toFixed(2);
      const messages = {
        slower: () => t("Reading speed of this chat: {speed}x (say \"normal speed\" to reset)", { speed }),
        faster: () => t("Reading speed of this chat: {speed}x (say \"normal speed\" to reset)", { speed }),
        shorter: () => t("Shorter spoken answers in this chat (say \"longer answers\" to undo)"),
        longer: () => t("Spoken answers back to their usual length in this chat"),
        reset: () => t("Reading back to normal in this chat"),
      };
      showToast(messages[command]());
    } catch (error) {
      showToast(error.message, { error: true });
    }
  }
}

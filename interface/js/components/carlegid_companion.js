/**
 * CarlEgid's own companion window for VS Code (the owner, 2026-11-21: a click on its face in the editor's chat opens
 * its animated photograph with its voice). The page interface/companion.html shows only this window; the extension
 * opens it in a small window of its own (integrations/vscode-carlegid/src/companion.js).
 *
 *  - always CarlEgid's face (CompanionPhoto with face "carlegid": the engine shows its photograph whatever the self,
 *    with blinking, gaze, 2.5D / 3D and the lips' shapes of its clips); the drawn companion when its photograph cannot
 *    be shown (avatar_photo off, the avatar app not running)
 *  - its answers in the editor reach it through the engine (companion_feed.js) and are read aloud with its own voice
 *    (VoiceOutput speaker "carlegid"), sentence by sentence while they are written, its lips on its voice and its face
 *    on its words (companion_mood.js); its speaker grey: its lips say the words, no voice
 *  - over every window: on Linux the extension opens this page in its own X11 app window and asks the window manager to
 *    keep it above the others (?ontop=1: one window, no float button); elsewhere the float button, and only it, moves
 *    the window into a Document Picture-in-Picture window (else a popup), and pressed again brings it back: never two
 *  - its microphone (companion_ear.js): a click and the user talks to CarlEgid's chat open in VS Code, the answer read aloud
 *  - owner only, as its photograph: anybody else gets a short notice and nothing listens
 */

import { mark, t } from "../i18n/index.js";
import { el, icon } from "../utils/dom.js";
import { ICONS } from "../utils/icons.js";
import { CompanionAvatar } from "./companion_avatar.js";
import { CompanionEar } from "./companion_ear.js";
import { CompanionFeed } from "./companion_feed.js";
import { detectExpression } from "./companion_mood.js";
import { CompanionPhoto } from "./companion_photo.js";
import { CompanionPopout, popoutKind } from "./companion_popout.js";
import { RATE, textLevels } from "./silent_speech.js";

export const FACE = "carlegid";
const SPEAKER_KEY = "carlegid.companion.vscode.speaker";       // "0": its speaker grey (remembered in this browser)
const EXPRESSION_HOLD_MS = 6000;
const STATE_LABELS = { idle: mark("Ready"), listening: mark("Listening..."), thinking: mark("Thinking..."),
  speaking: mark("Speaking...") };
const EAR_NOTES = { sent: mark("Sent to CarlEgid in VS Code: {text}"), unheard: mark("I did not understand: try again"),
  nobody: mark("No CarlEgid chat of VS Code is listening: click the CarlEgid icon in VS Code again"), error: mark("Microphone: {text}") };

export class CarlEgidCompanion {
  /** `onTop`: the window is already kept over the others (the extension's own app window): no float button. */
  constructor({ client, voiceOutput, root = document.body, onTop = false, voiceInput = null }) {
    Object.assign(this, { client, voiceOutput, root, onTop });
    this.listening = false;
    this.ear = new CompanionEar({ client, voiceOutput, voiceInput, onState: (state, text) => this.onEar(state, text) });
    this.state = "idle";
    this.speaking = false;
    this.thinking = false;
    this.avatar = null;
    this.mouthTimer = null;
    voiceOutput.speaker = FACE;                                  // its own voice, whatever the self
    voiceOutput.events.addEventListener("play", (event) => this.onPlay(event.detail));
    voiceOutput.events.addEventListener("end", () => this.onSpeechEnd());
    voiceOutput.events.addEventListener("stop", () => this.onSpeechEnd());
    this.feed = new CompanionFeed(client, (event) => this.onFeed(event), { onState: (state) => this.onFeedState(state) });
  }

  /** Builds the window (its photograph when the engine can show it) and starts listening to the editor. */
  async start() {
    const view = await CompanionPhoto.view(this.client, FACE);
    if (!view) return this.refuse();                             // not the owner (or an engine without it)
    // its photograph only when the engine shows CarlEgid's face (without it another face would show): else drawn
    this.photo = view.enabled && view.reachable && view.who === FACE ? view : null;
    this.build();
    this.avatar.start();
    this.feed.start();
    this.refreshState();
    return true;
  }

  refuse() {
    this.root.append(el("p.companion-page-notice", { role: "alert",
      text: t("Only the owner of CarlEgid can open its avatar window") }));
    return false;
  }

  build() {
    const label = t("CarlEgid's animated companion");
    const frame = this.photo ? CompanionPhoto.frame(this.photo.embed_url, label)
      : el("canvas.companion-canvas", { role: "img", "aria-label": label });
    this.avatar = this.photo ? new CompanionPhoto(frame, this.client, this.photo, { face: FACE })
      : new CompanionAvatar(frame, { character: "human" });
    this.speakerButton = el("button.toggle-chip.companion-voice.companion-speaker", { type: "button",
      onclick: () => this.toggleSpeaker() }, [icon(ICONS.speaker)]);
    this.micButton = el("button.toggle-chip.companion-voice.companion-mic", { type: "button",
      title: t("Talk to CarlEgid: what you say goes to its chat in VS Code"),
      "aria-label": t("Talk to CarlEgid: what you say goes to its chat in VS Code"), "aria-pressed": "false",
      onclick: () => this.ear.toggle() }, [icon(ICONS.mic)]);
    this.popButton = !this.onTop && popoutKind() ? el("button.icon-button.small.companion-popout", { type: "button",
      onclick: () => this.toggleFloat() }) : null;
    const close = el("button.icon-button.small", { type: "button", title: t("Close CarlEgid's window"),
      "aria-label": t("Close CarlEgid's window"), onclick: () => this.close() }, [icon(ICONS.close)]);
    const header = el("div.companion-header", {}, [el("span.companion-name", { text: "CarlEgid" }), this.popButton, close]);
    const modes = this.photo ? [this.avatar.modeButtons()] : [];
    const buttons = el("div.companion-buttons", {}, [...modes,
      el("div.companion-modes.companion-window", { role: "group" }, [this.speakerButton, this.micButton])]);
    this.note = el("p.companion-float-hint", { hidden: true, "aria-live": "polite" });     // what its microphone did
    this.status = el("div.companion-status", { "aria-live": "polite" });
    this.panel = el("div.companion-panel.companion-carlegid", {}, [header, frame, buttons, this.note, this.status]);
    this.root.append(this.panel);
    this.popout = new CompanionPopout(this.panel, { title: "CarlEgid", onMove: (win) => this.onMove(win),
      onResize: () => this.avatar?.resize() });
    this.applySpeaker();
    this.markFloat();
    // its window closed by the system (its X, the window manager): the avatar app's webcam is released all the same
    window.addEventListener("pagehide", () => this.releaseWebcam());
  }

  /** The webcam that follows the speaker's face is the avatar app's own: released when this page goes (keepalive). */
  releaseWebcam() {
    if (this.avatar?.gaze !== "face") return;
    try {
      fetch(this.client.url("/api/avatar-photo/gaze"), { method: "POST", keepalive: true,
        headers: { "Content-Type": "application/json", ...this.client.authHeaders() },
        body: JSON.stringify({ gaze: "face", active: false }) });
    } catch (_) { /* the engine is gone too */ }
  }

  // ------------------------------------------------------------ window
  get speakerOn() {
    try { return localStorage.getItem(SPEAKER_KEY) !== "0"; } catch (_) { return true; }
  }

  toggleSpeaker() {
    try { localStorage.setItem(SPEAKER_KEY, this.speakerOn ? "0" : "1"); } catch (_) { /* this time only */ }
    this.applySpeaker();
  }

  /** Green: its answers read aloud; grey: its lips say them without a voice (a reading in progress goes quiet). */
  applySpeaker() {
    const on = this.speakerOn;
    if (!on && this.voiceOutput.speaking) this.voiceOutput.hush();
    this.voiceOutput.silent = !on;
    this.speakerButton.classList.toggle("on", on);
    this.speakerButton.setAttribute("aria-pressed", String(on));
    this.speakerButton.title = on ? t("The speaker is on: the answers in VS Code are read aloud (click: only the lips move)")
      : t("The speaker is off: the lips move on the words, no voice (click: read aloud)");
    this.speakerButton.setAttribute("aria-label", this.speakerButton.title);
  }

  /** Over every window (from the float button: the separate window needs the click), or back in this page; a
   *  second press while it opens waits for the same window (popOut shares it), never a second one. */
  toggleFloat() {
    if (this.popout.open) return this.popout.popIn();
    return this.popout.popOut().then((ok) => {
      if (!ok) this.showNote(t("The browser did not open the floating window: CarlEgid stays in this one"));
    });
  }

  showNote(text) {
    this.note.textContent = text;
    this.note.hidden = !text;
  }

  /** Its microphone: green while it listens; what happened to the user's words under the picture. */
  onEar(state, text = "") {
    this.listening = state === "listening";
    this.micButton.classList.toggle("on", this.listening);
    this.micButton.setAttribute("aria-pressed", String(this.listening));
    this.showNote(EAR_NOTES[state] ? t(EAR_NOTES[state], { text: String(text).slice(0, 120) }) : "");
    if (state === "sent") this.thinking = true;
    this.refreshState();
  }

  onMove(win) {
    if (win) win.document.title = "CarlEgid";
    this.avatar?.rehome?.();
    this.markFloat();
  }

  markFloat() {
    const out = Boolean(this.popout?.open);
    if (!this.popButton) return;
    this.popButton.replaceChildren(icon(out ? ICONS.popIn : ICONS.popOut));
    this.popButton.classList.toggle("on", out);
    this.popButton.setAttribute("aria-pressed", String(out));
    this.popButton.title = out ? t("Back in this window") : t("Keep CarlEgid over every window: you can move it anywhere");
    this.popButton.setAttribute("aria-label", this.popButton.title);
    setTimeout(() => this.avatar?.resize(), 0);
  }

  /** Closed: nothing listens any more (the editor stops relaying), the voice stops, the page's window closes. */
  close() {
    this.feed.stop();
    this.voiceOutput.stop();
    this.avatar?.stop();
    this.popout?.popIn(true);
    window.close();
    // a tab the browser will not close by script: it says so, nothing runs any more
    setTimeout(() => this.panel.replaceChildren(el("p.companion-page-notice", { text: t("You can close this tab") })), 300);
  }

  // ------------------------------------------------------------ its answers in the editor
  onFeed(event) {
    const output = this.voiceOutput;
    if (event.kind === "start") {
      output.beginStream();                                   // a new turn: what it was still saying stops
      this.thinking = true;
    } else if (event.kind === "text") {
      if (!output.stream) output.beginStream();               // opened in the middle of a turn: from here on
      output.pushText(event.text || "");
    } else if (event.kind === "withdraw") {
      output.withdraw();
    } else if (event.kind === "flush") {
      output.flushStream();
    } else if (event.kind === "end") {
      this.thinking = false;
      output.endStream();
    }
    this.refreshState();
  }

  onFeedState(state) {
    if (state === "refused") this.status.textContent = t("Only the owner of CarlEgid can open its avatar window");
  }

  refreshState() {
    const state = this.listening ? "listening" : this.speaking ? "speaking" : this.thinking ? "thinking" : "idle";
    if (!this.avatar) return;
    if (state !== this.state) this.avatar.setState(state);
    this.state = state;
    this.status.textContent = t(STATE_LABELS[state]);
  }

  setExpression(expression) {
    this.avatar?.setExpression(expression);
    clearTimeout(this.expressionTimer);
    if (expression !== "neutral") this.expressionTimer = setTimeout(() => this.avatar?.setExpression("neutral"), EXPRESSION_HOLD_MS);
  }

  // ------------------------------------------------------------ lip sync
  onPlay({ audio, text, silent }) {
    this.speaking = true;
    this.refreshState();
    if (text) this.setExpression(detectExpression(text));
    if (silent) {
      if (this.avatar.speakText) this.avatar.speakText(text);
      else this.drawnMouth(() => textLevels(text), true);
    } else if (this.avatar.speakAudio) {
      this.avatar.speakAudio(audio);                          // its photograph: its mouth on its voice
    } else {
      this.drawnMouth(() => null, false, audio);
    }
  }

  /** The drawn companion's mouth: the syllables of a silent sentence, or a rough movement while the audio plays. */
  drawnMouth(levelsOf, silent, audio = null) {
    clearInterval(this.mouthTimer);
    const levels = levelsOf();
    const started = performance.now();
    this.mouthTimer = setInterval(() => {
      const index = Math.floor((performance.now() - started) / 1000 * RATE);
      const over = silent ? index >= levels.length : (!audio || audio.paused || audio.ended);
      if (over) {
        clearInterval(this.mouthTimer);
        this.avatar?.setMouth(0, 0);
        return;
      }
      this.avatar?.setMouth(silent ? levels[index] : 0.25 + Math.random() * 0.6, 0);
    }, silent ? 40 : 110);
  }

  onSpeechEnd() {
    clearInterval(this.mouthTimer);
    this.speaking = false;
    clearTimeout(this.speechEndTimer);
    this.speechEndTimer = setTimeout(() => this.refreshState(), 120);   // no flicker between two sentences
  }
}

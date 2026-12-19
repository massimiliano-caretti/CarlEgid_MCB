/**
 * CarlEgid's animated companion window (the Entity: no persona to choose, CLAUDE.md).
 *
 *  - loads the built-in voice settings and avatar ("personas" of the engine) into appState.personas: the chat and the
 *    voice reading use only the default one, CarlEgid's own (currentPersona())
 *  - the companion is a floating, draggable window with CarlEgid's animated avatar: it lip-syncs with the
 *    TTS audio (WebAudio AnalyserNode), listens while the microphone records, thinks while CarlEgid works,
 *    and changes expression from what it is saying (companion_mood.js)
 *  - for the owner, with integrations.avatar_photo on and the avatar app running, CarlEgid's own animated face takes the
 *    drawn character's place (companion_photo.js, avatar_faces.py), its name on the window
 *  - the window can leave the browser (companion_popout.js): the same node in a Picture-in-Picture or popup window
 *  - companionChip(): the companion switch for the top toolbar
 *  - the Entity's living form in the top bar (F063, entityAvatarOn): entity_avatar.js, imported only while it is on
 */

import { featureOn } from "../state/features.js";
import { mark, t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { el, icon } from "../utils/dom.js";
import { CARLEGID_FACE, ICONS } from "../utils/icons.js";
import { CompanionAvatar } from "./companion_avatar.js";
import { CompanionPhoto } from "./companion_photo.js";
import { CompanionPopout, popoutKind } from "./companion_popout.js";
import { tempoControl } from "./companion_tempo.js";
import { showToast } from "./toast.js";
import { detectExpression } from "./companion_mood.js";
import { RATE, textLevels } from "./silent_speech.js";

export const DEFAULT_PERSONA_ID = "assistant";      // CarlEgid's own voice settings and avatar
const POSITION_KEY = "carlegid.companion.position";
const POPOUT_KEY = "carlegid.companion.popout";     // "1": the window was out of the browser (reopened on a click)
const EXPRESSION_HOLD_MS = 6000;          // an expression fades back to neutral after a while
const ANALYSER_FFT = 1024;
const STATE_LABELS = {
  idle: mark("Ready"),
  listening: mark("Listening..."),
  thinking: mark("Thinking..."),
  speaking: mark("Speaking..."),
};

/** CarlEgid's own voice settings and avatar: the default persona of the engine (null until loaded). */
export function currentPersona() {
  return (appState.get("personas") || []).find((p) => p.id === DEFAULT_PERSONA_ID) || null;
}

/** The companion switch for the toolbar (null until the voice settings are loaded). */
export function companionChip() {
  if (!(appState.get("personas") || []).length) return null;
  const on = Boolean(appState.get("preferences").companion);
  return el(`button.toggle-chip${on ? ".on" : ""}`, {
    title: t("Shows CarlEgid's animated avatar"),
    "aria-pressed": String(on),
    onclick: () => appState.setPreference("companion", !on),
  }, [icon(ICONS.waves), el("span.chip-label", { text: t("Animated avatar") })]);
}

/** The living form in the top bar: this browser's switch, else interface.entity_avatar (off). */
export function entityAvatarOn(preferences = appState.get("preferences"), config = appState.get("config")) {
  return Boolean(preferences?.entityAvatar ?? config?.entity_avatar);
}

export class CompanionController {
  constructor({ client, voiceOutput, voiceInput }) {
    Object.assign(this, { client, voiceOutput, voiceInput });
    this.state = "idle";
    this.speaking = false;
    this.listening = false;
    this.audioContext = null;
    this.analyser = null;
    this.source = null;
    this.expressionTimer = null;
    this.panel = null;
    this.avatar = null;
    this.entity = null;                       // the living form's promise, while it is on

    voiceOutput.getPersona = () => currentPersona()?.id || null;
    voiceOutput.events.addEventListener("play", (event) => this.onPlay(event.detail));
    voiceOutput.events.addEventListener("end", () => this.onSpeechEnd());
    voiceOutput.events.addEventListener("stop", () => this.onSpeechEnd());
    voiceInput.events.addEventListener("listen-start", () => { this.listening = true; this.refreshState(); });
    voiceInput.events.addEventListener("listen-end", () => { this.listening = false; this.refreshState(); });
    voiceInput.events.addEventListener("level", (event) => this.avatar?.setLevel(Math.min(1, event.detail.level * 12)));

    appState.on("config", () => { this.reload(); this.syncEntity(); });    // also after signing in or out
    appState.on("preferences", () => { this.syncVisibility(); this.syncEntity(); });
    appState.on("personas", () => this.syncVisibility());
    appState.on("voiceMode", () => this.syncVisibility());
    appState.on("busy", (busy) => {
      this.refreshState();
      if (!busy) this.onMessages(appState.get("messages"));       // end of the turn: react to the answer
    });
    appState.on("messages", (messages) => { this.onMessages(messages); this.avoidComposer(); });
    window.addEventListener("resize", () => { this.avatar?.resize(); this.avoidComposer(); });
  }

  async reload() {
    if (!featureOn(appState.get("config"), "voice")) return;   // not in this profile (I217): no personas
    try {
      appState.set({ personas: await this.client.personas() });
    } catch (_) { /* engine without personas: the toolbar simply shows none */ }
    const photo = await CompanionPhoto.view(this.client, "carlegid");    // owner only: others get none
    const usable = Boolean(photo?.enabled && photo?.reachable);
    if (usable !== Boolean(this.photo) && this.panel) this.rebuild();
    this.photo = usable ? photo : null;
    this.syncVisibility();
  }

  rebuild() {
    this.hide();
    this.panel.remove();
    this.dock.remove();
    this.panel = null;
    this.avatar = null;
  }

  get visible() {
    const preferences = appState.get("preferences");
    return Boolean((preferences.companion || appState.get("voiceMode")) && currentPersona());
  }

  // ------------------------------------------------------------ window
  /** The window's title: always the Entity's, "CarlEgid" by its CE mark (the owner, 27/11: no persona's emoji or
   *  name), whatever the persona or the face shown. */
  markName() {
    const name = "CarlEgid";
    this.panel.querySelector(".companion-name").textContent = name;
    this.dock.querySelector(".companion-name").textContent = name;
    if (this.popout?.win?.document) this.popout.win.document.title = name;          // out of the browser too
  }

  syncVisibility() {
    if (!this.visible) {
      this.hide();
      return;
    }
    if (!this.panel) this.build();
    const persona = currentPersona();
    this.avatar.setLook(persona.avatar || {});
    this.markName();
    this.markWindow();
    if (this.size === "min") { this.popout.popIn(true); this.panel.hidden = true; this.avatar.stop(); this.syncSilent(); return; }
    const shown = this.panel.hidden;
    this.panel.hidden = false;
    if (shown) this.popOutAgain();
    this.avatar.resize();
    this.avatar.start();
    this.refreshState();
    this.syncSilent();
    this.avoidComposer();
  }

  /**
   * In its default corner the window never lies over the Send button: an empty chat centres the message box, and at
   * 1280x900 the window covered Send (T19's first use). It then moves up above the box, and goes back to its corner
   * once the box is at the bottom again; a place the user dragged it to is kept as it is.
   */
  avoidComposer() {
    requestAnimationFrame(() => {
      const panel = this.panel;
      if (!panel || panel.hidden || panel.style.left || this.size !== "normal") return;
      panel.style.bottom = "";                                             // the corner of the stylesheet first
      const send = document.querySelector("#composer .send-button")?.getBoundingClientRect();
      const box = document.getElementById("composer")?.getBoundingClientRect();
      const own = panel.getBoundingClientRect();
      if (!send?.height || !box?.height || !own.height) return;
      const covers = own.left < send.right && own.right > send.left && own.top < send.bottom && own.bottom > send.top;
      if (covers && box.top - own.height - 12 >= 0) panel.style.bottom = `${window.innerHeight - box.top + 12}px`;
    });
  }

  build() {
    const canvas = this.photo ? CompanionPhoto.frame(this.photo.embed_url, t("Animated companion"))
      : el("canvas.companion-canvas", { role: "img", "aria-label": t("Animated companion") });
    const status = el("div.companion-status", { "aria-live": "polite" });
    const button = (key, onclick) => el(`button.icon-button.small.companion-${key}`, { type: "button", onclick });
    // its speaker and its microphone (owner, 2026-11-16): two buttons bordered like the others, each on and off by
    // itself; green = on, grey = off; they keep the window open
    this.speakerButton = el("button.toggle-chip.companion-voice.companion-speaker", { type: "button",
      onclick: () => this.toggleSpeaker() }, [icon(ICONS.speaker)]);
    this.micButton = el("button.toggle-chip.companion-voice.companion-mic", { type: "button",
      onclick: () => this.toggleMic() }, [icon(ICONS.mic)]);
    // large in the page; out of the browser it maximises the window on the screen it is on (owner, 2026-11-16)
    this.sizeButton = button("size", () => (this.poppedOut ? this.toggleMaximize()
      : this.setSize(this.size === "max" ? "normal" : "max")));
    // out of the browser (owner, 2026-11-16): the window becomes an OS window, movable anywhere on the desktop
    this.popButton = popoutKind() ? button("popout", () => this.togglePopout()) : null;
    const minimize = el("button.icon-button.small", { type: "button", title: t("Send the avatar's window to the bar"),
      "aria-label": t("Send the avatar's window to the bar"), onclick: () => this.setSize("min") }, [icon(ICONS.minimize)]);
    // silent under the picture with the others; send to the bar and large on top, by the close (owner, 2026-11-12)
    const own = el("div.companion-modes.companion-window", { role: "group" }, [this.speakerButton, this.micButton]);
    const header = el("div.companion-header", {}, [
      el("img.companion-mark", { src: CARLEGID_FACE, alt: "", "aria-hidden": "true" }), el("span.companion-name"), minimize, this.sizeButton, this.popButton,
      el("button.icon-button.small", {
        title: t("Hide the companion"), "aria-label": t("Hide the companion"),
        onclick: () => {
          appState.setPreference("companion", false);
          if (appState.get("voiceMode")) this.hide();
        },
      }, [icon(ICONS.close)]),
    ]);
    this.avatar = this.photo ? new CompanionPhoto(canvas, this.client, this.photo, { face: "carlegid" })
      : new CompanionAvatar(canvas);
    const modes = this.photo ? [this.avatar.modeButtons()] : [];       // the photograph or the 3D head
    // every button under the picture on one row as far as it goes, the rest on the next (owner, 2026-11-17)
    const buttons = el("div.companion-buttons", {}, [...modes, own, tempoControl(this.client)]);   // + the voice's pace
    this.panel = el("div.companion-panel", { hidden: true }, [header, canvas, buttons, status]);
    // the window in the bar (owner, 2026-11-12): its name; a click brings the window back
    this.dock = el("button.companion-dock", { type: "button", hidden: true, title: t("Show the avatar's window again"),
      onclick: () => this.setSize("normal") }, [icon(ICONS.waves), el("span.companion-name")]);
    document.body.append(this.panel, this.dock);
    this.popout = new CompanionPopout(this.panel, { title: t("Animated companion"),
      onMove: (win, keep) => this.onPopoutMove(win, keep), onResize: () => this.avatar?.resize() });
    this.restorePosition();
    this.enableDragging(header);
    header.addEventListener("dblclick", (event) => {          // out: a double click on its title bar, as on any window
      if (this.poppedOut && !event.target.closest("button")) this.toggleMaximize();
    });
  }

  hide() {
    if (!this.panel) return;
    this.popout.popIn(true);                          // closed or sent to the bar: shown again out, on a click
    this.panel.hidden = true;
    this.dock.hidden = true;
    this.avatar.stop();
    this.syncSilent();
  }

  get size() {
    return appState.get("preferences").companionSize || "normal";
  }

  /** The speaker green: the answers are read aloud. */
  get speakerOn() {
    return appState.get("preferences").companionSpeaker !== false;
  }

  /** The microphone green: CarlEgid listens (dictation, wake word, the voice conversation). */
  get micOn() {
    return appState.get("preferences").companionMic !== false;
  }

  /** The speaker: on and off by itself; the window stays open. */
  toggleSpeaker() {
    this.keepOpen();
    appState.setPreference("companionSpeaker", !this.speakerOn);
  }

  /** The microphone: green starts the voice conversation, grey ends it (chat_voice.js follows the preference). */
  toggleMic() {
    const on = this.micOn;
    this.keepOpen();
    appState.setPreference("companionMic", !on);
    if (!on) appState.set({ voiceRequest: Date.now() });   // green asked: it starts even if the switch already was
  }

  keepOpen() {
    if (!appState.get("preferences").companion) appState.setPreference("companion", true);
  }

  /** The window: "normal", "max" (large, centred) or "min" (docked in the bar). */
  setSize(size) {
    appState.setPreference("companionSize", size);
  }

  // ------------------------------------------------------------ out of the browser
  get poppedOut() { return Boolean(this.popout?.open); }

  /** The window out of the browser, or back in the page (from a click: opening a window needs the gesture). */
  togglePopout() {
    if (this.poppedOut) {
      this.popout.popIn();
      return;
    }
    this.popout.popOut().then((ok) => {
      if (!ok) showToast(t("The browser did not open the separate window: the avatar stays in the page"));
    });
  }

  /** Out of the browser: the window fills the screen it is on, or goes back to its size (from a click). */
  toggleMaximize() {
    this.popout.toggleMaximize().then((ok) => {
      if (!ok) showToast(t("The browser did not open the larger window: the avatar's window stays as it is"));
    });
  }

  /** Shown again (from a click) after it was out of the browser: out again; never without a gesture. */
  popOutAgain() {
    if (this.poppedOut || !rememberedOut() || !navigator.userActivation?.isActive) return;
    this.popout.popOut().catch(() => {});
  }

  /** `win`: its own window, null back in the page; `keep`: back only because it was closed or the page left. */
  onPopoutMove(win, keep = false) {
    if (win || !keep) rememberOut(Boolean(win));
    if (win) win.document.title = this.panel.querySelector(".companion-name").textContent || win.document.title;
    else this.restorePosition();
    this.avatar?.rehome?.();
    this.markWindow();
  }

  markPopout() {
    if (!this.popButton) return;
    const out = this.poppedOut;
    this.popButton.replaceChildren(icon(out ? ICONS.popIn : ICONS.popOut));
    this.popButton.classList.toggle("on", out);
    this.popButton.setAttribute("aria-pressed", String(out));
    this.popButton.title = out ? t("Put the avatar's window back in the page")
      : t("Take the avatar's window out of the browser: you can move it anywhere on the screen");
    this.popButton.setAttribute("aria-label", this.popButton.title);
  }

  markWindow() {
    this.panel.classList.toggle("maximized", this.size === "max");
    this.dock.hidden = this.size !== "min";
    const out = this.poppedOut;
    const max = out ? this.popout.maximized : this.size === "max";
    this.sizeButton.replaceChildren(icon(max ? ICONS.restore : ICONS.maximize));
    this.sizeButton.setAttribute("aria-pressed", String(max));
    this.sizeButton.title = out
      ? (max ? t("Back to the window's earlier size and place") : t("Maximise the avatar's window on its screen"))
      : (max ? t("Back to the small window") : t("Make the avatar's window large"));
    this.sizeButton.setAttribute("aria-label", this.sizeButton.title);
    this.markPopout();
    markChip(this.speakerButton, this.speakerOn, t("The avatar's speaker is on: the answers are read aloud (click: only the lips move)"),
      t("The avatar's speaker is off: the lips move on the words, no voice (click: read aloud)"));
    markChip(this.micButton, this.micOn, t("The avatar's microphone is on: CarlEgid listens to you (click: you write)"),
      t("The avatar's microphone is off: CarlEgid does not listen, you write (click: it listens)"));
    if (this.avatar) setTimeout(() => this.avatar?.resize(), 0);
  }

  /**
   * Its two switches (owner, 2026-11-16), while the window is shown. Speaker grey: an answer is never read aloud, the
   * lips say the words (a reading in progress goes on the lips); green: every answer is read aloud. Microphone grey:
   * it never records (dictation, wake word, voice conversation), a recording stops at once and is thrown away.
   */
  syncSilent() {
    const shown = this.visible;
    const mute = Boolean(shown && !this.speakerOn);
    const deaf = Boolean(shown && !this.micOn);
    if (mute && !this.voiceOutput.silent && this.voiceOutput.speaking) this.voiceOutput.hush();
    this.voiceOutput.silent = mute;
    this.voiceOutput.aloud = Boolean(shown && this.speakerOn);
    this.voiceInput.silent = deaf;
    if (deaf && (this.voiceInput.recording || this.voiceInput.starting)) this.voiceInput.cancel();
    if (appState.get("companionMicOff") !== deaf) appState.set({ companionMicOff: deaf });     // the wake word
    if (appState.get("silentCompanion") !== (mute && deaf)) appState.set({ silentCompanion: mute && deaf });   // as before
  }

  restorePosition() {
    try {
      const saved = JSON.parse(localStorage.getItem(POSITION_KEY) || "null");
      if (saved && Number.isFinite(saved.left) && Number.isFinite(saved.top)) this.placeAt(saved.left, saved.top);
    } catch (_) { /* default corner */ }
  }

  placeAt(left, top) {
    const maxLeft = window.innerWidth - (this.panel.offsetWidth || 220);
    const maxTop = window.innerHeight - (this.panel.offsetHeight || 260);
    this.panel.style.left = `${Math.max(0, Math.min(maxLeft, left))}px`;
    this.panel.style.top = `${Math.max(0, Math.min(maxTop, top))}px`;
    this.panel.style.right = "auto";
    this.panel.style.bottom = "auto";
  }

  enableDragging(handle) {
    handle.addEventListener("pointerdown", (event) => {
      if (this.poppedOut || event.target.closest("button")) return;      // out: the system moves the window
      const rect = this.panel.getBoundingClientRect();
      const dx = event.clientX - rect.left;
      const dy = event.clientY - rect.top;
      handle.setPointerCapture(event.pointerId);
      const move = (moveEvent) => this.placeAt(moveEvent.clientX - dx, moveEvent.clientY - dy);
      const up = () => {
        handle.removeEventListener("pointermove", move);
        handle.removeEventListener("pointerup", up);
        const box = this.panel.getBoundingClientRect();
        try { localStorage.setItem(POSITION_KEY, JSON.stringify({ left: box.left, top: box.top })); } catch (_) { /* not saved */ }
      };
      handle.addEventListener("pointermove", move);
      handle.addEventListener("pointerup", up);
    });
  }

  // ------------------------------------------------------------ state
  refreshState() {
    const state = this.speaking ? "speaking" : this.listening ? "listening" : appState.get("busy") ? "thinking" : "idle";
    this.state = state;
    if (!this.avatar) return;
    this.avatar.setState(state);
    const status = this.panel.querySelector(".companion-status");
    status.textContent = t(STATE_LABELS[state]);
  }

  /** The living form shown or removed with its switch (it follows this controller's voice and the chat itself). */
  syncEntity() {
    const on = entityAvatarOn();
    const anchor = document.querySelector(".topbar .topbar-title");
    if (on && !this.entity && anchor) {
      this.entity = import("./entity_avatar.js").then((module) => module.mountEntity(anchor, this));
      this.entity.catch(() => { this.entity = null; });
    } else if (!on && this.entity) {
      this.entity.then((form) => form.destroy(), () => {});
      this.entity = null;
    }
  }

  /** A chat event (chat_controller.js eventObservers), for the living form. */
  observeChat(event) {
    this.entity?.then((form) => form.observeChat(event), () => {});
  }

  setExpression(expression) {
    if (!this.avatar) return;
    this.avatar.setExpression(expression);
    clearTimeout(this.expressionTimer);
    if (expression !== "neutral") this.expressionTimer = setTimeout(() => this.avatar?.setExpression("neutral"), EXPRESSION_HOLD_MS);
  }

  /** A finished answer (no voice reading): the companion reacts to it. */
  onMessages(messages) {
    if (this.speaking || appState.get("busy") || !this.visible) return;
    const last = [...(messages || [])].reverse().find((m) => m.role === "assistant" && m.content);
    if (last && last.id !== this.lastReacted) {
      this.lastReacted = last.id;
      this.setExpression(detectExpression(last.content));
    }
  }

  // ------------------------------------------------------------ lip sync
  onPlay({ audio, text, silent }) {
    this.speaking = true;
    this.refreshState();
    if (text) this.setExpression(detectExpression(text));
    if (!this.visible) return;
    if (silent) {                                      // the lips on the words, no voice (silent_speech.js)
      if (this.avatar?.speakText) this.avatar.speakText(text);
      else this.mouthFromText(text);
      return;
    }
    if (this.avatar?.speakAudio) {                     // the photograph: its mouth follows the voice (companion_photo.js)
      this.avatar.speakAudio(audio);
      return;
    }
    const analyser = this.routeVoice(audio);
    if (analyser) this.avatar.attachAnalyser(analyser);
    else this.fallbackMouth(audio);
  }

  /** The analyser on the voice's audio element, routed once (an element has one source: the living form shares it). */
  routeVoice(audio) {
    const analyser = this.ensureAnalyser();
    if (!analyser || this.routed === audio) return analyser;
    try {
      this.source?.disconnect();
      this.source = this.audioContext.createMediaElementSource(audio);
      this.source.connect(analyser);
      this.routed = audio;
      return analyser;
    } catch (_) {
      return null;
    }
  }

  /**
   * The analyser, only if the audio context is already running: routing a playing element through a suspended
   * context would silence it, so in that case the reading stays untouched and the mouth is animated without it.
   */
  ensureAnalyser() {
    try {
      if (!this.audioContext) {
        this.audioContext = new AudioContext();
        this.analyser = this.audioContext.createAnalyser();
        this.analyser.fftSize = ANALYSER_FFT;
        this.analyser.smoothingTimeConstant = 0.5;
        this.analyser.connect(this.audioContext.destination);
      }
      if (this.audioContext.state !== "running") {
        this.audioContext.resume().catch(() => {});
        return null;
      }
      return this.analyser;
    } catch (_) {
      return null;
    }
  }

  /** A mouth timer on the clock of the window that shows it (a hidden page's timers are throttled). */
  mouthTimer(tick, ms) {
    this.stopMouthTimer();
    this.timerView = this.panel?.ownerDocument.defaultView || window;
    this.fallbackTimer = this.timerView.setInterval(tick, ms);
  }

  stopMouthTimer() {
    try { this.timerView?.clearInterval(this.fallbackTimer); } catch (_) { /* its window is gone with it */ }
    this.fallbackTimer = null;
  }

  /** Mouth movement without audio analysis (approximate, while the audio element plays). */
  fallbackMouth(audio) {
    this.avatar.attachAnalyser(null);
    this.mouthTimer(() => {
      if (audio.paused || audio.ended) {
        this.stopMouthTimer();
        this.avatar?.setMouth(0, 0);
        return;
      }
      this.avatar?.setMouth(0.25 + Math.random() * 0.6, Math.random() * 2 - 1);
    }, 110);
  }

  /** The drawn companion's mouth on the words of a silent answer. */
  mouthFromText(text) {
    const levels = textLevels(text);
    const started = performance.now();
    this.avatar.attachAnalyser(null);
    this.mouthTimer(() => {
      const index = Math.floor((performance.now() - started) / 1000 * RATE);
      if (index >= levels.length) {
        this.stopMouthTimer();
        this.avatar?.setMouth(0, 0);
        return;
      }
      this.avatar?.setMouth(levels[index], 0);
    }, 40);
  }

  onSpeechEnd() {
    this.stopMouthTimer();
    this.avatar?.attachAnalyser(null);
    try { this.source?.disconnect(); } catch (_) { /* already disconnected */ }
    this.source = this.routed = null;
    // Between two sentences of a streamed answer the next "play" arrives at once: no flicker to "thinking"
    this.speaking = false;
    clearTimeout(this.speechEndTimer);
    this.speechEndTimer = setTimeout(() => this.refreshState(), 120);
  }
}

/** One of its switches: green and pressed when on, its tooltip and label the state and what a click does. */
function markChip(button, on, titleOn, titleOff) {
  button.classList.toggle("on", on);
  button.setAttribute("aria-pressed", String(on));
  button.title = on ? titleOn : titleOff;
  button.setAttribute("aria-label", button.title);
}

function rememberedOut() {
  try { return localStorage.getItem(POPOUT_KEY) === "1"; } catch (_) { return false; }
}

function rememberOut(out) {
  try { localStorage.setItem(POPOUT_KEY, out ? "1" : "0"); } catch (_) { /* not remembered */ }
}

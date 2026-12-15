/**
 * CarlEgid's animated face (the avatar app, engine/integrations/avatar_photo.py), in place of the
 * drawn companion: the same methods as CompanionAvatar, so the companion window drives either one.
 *
 *  - the picture is the avatar app's own avatar-only page in an <iframe> (http://127.0.0.1 is a secure context, so the
 *    HTTPS interface may frame it on this computer)
 *  - every command goes through the engine (owner only): the face follows CarlEgid's state (POST /api/avatar-photo/
 *    expression, at every change of state and every REFRESH_MS while shown), never the words of the answer; the
 *    mouth talks while its voice plays (POST /api/avatar-photo/speech)
 *  - the voice's loudness (levels(): RMS every 1 / RATE s of the decoded audio, scaled to its loud end) drives the
 *    avatar's lip_sync from the moment the audio is at, so the mouth follows its own voice; when it cannot be decoded
 *    the mouth talks procedurally. The clip is also named (clipId(): its SHA-1) with that moment, so the engine adds
 *    the lips' shapes of what it says (integrations.avatar_photo.visemes, engine/integrations/lipsync)
 *  - a call that fails changes nothing on the page: the picture simply keeps its last face
 *  - two buttons under the picture (owner 2026-11-11): the animated photograph (the default) or the 3D head
 *    (POST /api/avatar-photo/mode); 3D is disabled while the avatar app has no 3D head
 *  - two gaze buttons: the eyes follow the pointer (its position, at most every LOOK_MS, POST /api/avatar-photo/look)
 *    or the speaker's face from this computer's webcam (the avatar app's eye contact); neither pressed: it looks ahead.
 *    The webcam is released whenever the window closes and taken again when it opens. With more than one webcam a
 *    choice under the buttons (remembered in this browser by its name: the numbers change when one is plugged in).
 *  - whose face: always CarlEgid's own (face=carlegid, engine/integrations/avatar_faces.py).
 *    Its face follows the words it says (setExpression: companion_mood.js's cue), it has no felt state; its 3D
 *    button is enabled only when its own 3D head was built
 */

import { mark, t } from "../i18n/index.js";
import { el, icon } from "../utils/dom.js";
import { textLevels } from "./silent_speech.js";

const REFRESH_MS = 30000;            // the mood drifts slowly: a new face at most this often while nothing happens
const RATE = 100;                    // levels a second (engine/integrations/avatar_photo.py RATE)
const FLOOR = 0.06;                  // quieter than this (of the loud end) is a closed mouth: breaths, pauses
const LOUD_END = 0.95;               // the quantile taken as a fully open mouth (one loud peak never sets the scale)

/** Mouth openness 0..1, RATE a second, from a decoded AudioBuffer (pure: exported for the tests). */
export function levels(channel, sampleRate) {
  const step = Math.max(1, Math.round(sampleRate / RATE));
  const rms = [];
  for (let start = 0; start < channel.length; start += step) {
    let sum = 0;
    const end = Math.min(channel.length, start + step);
    for (let i = start; i < end; i++) sum += channel[i] * channel[i];
    rms.push(Math.sqrt(sum / Math.max(1, end - start)));
  }
  const sorted = [...rms].sort((a, b) => a - b);
  const top = sorted[Math.floor((sorted.length - 1) * LOUD_END)] || 0;
  if (!top) return rms.map(() => 0);
  return rms.map((value) => {
    const level = Math.min(1, value / top);
    return level < FLOOR ? 0 : Math.round(level * 100) / 100;
  });
}

/** The clip's name for the engine (engine/integrations/lipsync/store.py): the hex SHA-1 of its bytes; null where the
 *  page has no Web Crypto (an insecure context): the levels alone then, as before. */
export async function clipId(data) {
  try {
    const digest = await crypto.subtle.digest("SHA-1", data);
    return [...new Uint8Array(digest)].map((byte) => byte.toString(16).padStart(2, "0")).join("");
  } catch (_) {
    return null;
  }
}

const LOOK_MS = 100;                 // pointer positions at most this often (ten a second)
const LOOK_STEP = 0.02;              // a smaller move than this is not sent
const GAZES = [["pointer", mark("Pointer"), mark("The eyes follow the pointer"), mark("The eyes follow the pointer")],
  ["face", mark("Face"), mark("The eyes follow the face of whoever speaks (webcam)"),
    mark("The eyes follow the face of whoever speaks (webcam)")]];
const WEBCAM_KEY = "carlegid.companion.webcam";
// Lucide's mouse-pointer-2 and smile (ISC)
const GAZE_ICONS = {
  pointer: '<path d="M4.037 4.688a.495.495 0 0 1 .651-.651l16 6.5a.5.5 0 0 1-.063.947l-6.124 1.58a2 2 0 0 0-1.438 1.435l-1.579 6.126a.5.5 0 0 1-.947.063z"/>',
  face: '<circle cx="12" cy="12" r="10"/><path d="M8 14s1.5 2 4 2 4-2 4-2"/><line x1="9" x2="9.01" y1="9" y2="9"/><line x1="15" x2="15.01" y1="9" y2="9"/>',
};
const MODES = [["2d", mark("2.5D"), mark("Show the animated photograph"), mark("Show the animated photograph")],
  ["3d", mark("3D"), mark("Show the 3D head"), mark("Show the 3D head")]];
/** The tooltip of a button for whose face is shown (index 2 another face's, 3 CarlEgid's). */
const titleOf = (entry, who) => entry[who === "carlegid" ? 3 : 2];

export class CompanionPhoto {
  /** `face`: "carlegid", the one face shown (the Entity's). */
  constructor(frame, client, view = {}, { face = "carlegid" } = {}) {
    this.frame = frame;
    this.client = client;
    this.face = face;
    this.state = "idle";
    this.timer = null;
    this.mode = view.has_3d ? view.mode || "2d" : "2d";    // a face without its own 3D head: its photograph
    this.has3d = Boolean(view.has_3d);
    this.gaze = view.gaze || "ahead";
    this.who = view.who || "carlegid";
    this.webcams = view.webcams || [];
    let saved = "";
    try { saved = localStorage.getItem(WEBCAM_KEY) || ""; } catch (_) { /* none remembered */ }
    this.webcam = this.webcams.find((camera) => camera.name === saved) || null;
    this.lastLook = null;
    this.onPointer = (event) => this.follow(event);
  }

  /** The buttons under the picture: the photograph or the 3D head; the eyes on the pointer or on the speaker. */
  modeButtons() {
    this.buttons = MODES.map(([mode, label]) => el("button.toggle-chip", {
      type: "button", text: t(label), onclick: () => this.choose(mode),
    }));
    // icons, not words (owner, 2026-11-17): a pointer arrow, a face; the word stays as the tooltip
    this.gazeButtons = GAZES.map(([gaze, label]) => el("button.toggle-chip.companion-gaze", {
      type: "button", title: t(label), "aria-label": t(label),
      onclick: () => this.chooseGaze(this.gaze === gaze ? "ahead" : gaze),     // pressed again: ahead
    }, [icon(GAZE_ICONS[gaze])]));
    this.markMode();
    return el("div.companion-controls", {}, [el("div.companion-modes", { role: "group" }, this.buttons),
      el("div.companion-modes", { role: "group" }, this.gazeButtons), this.webcamChoice()]);
  }

  /** Which webcam follows the speaker's face: only when this computer has more than one. */
  webcamChoice() {
    if (this.webcams.length < 2) return null;
    const select = el("select.companion-webcam", { title: t("Webcam that follows the face of whoever speaks"),
      "aria-label": t("Webcam") }, [el("option", { value: "", text: t("Default webcam"), selected: !this.webcam }),
      ...this.webcams.map((camera) => el("option", { value: String(camera.device), text: camera.name,
        selected: camera === this.webcam }))]);
    select.addEventListener("change", () => {
      this.webcam = this.webcams.find((camera) => String(camera.device) === select.value) || null;
      try { localStorage.setItem(WEBCAM_KEY, this.webcam?.name || ""); } catch (_) { /* not remembered */ }
      if (this.gaze === "face") this.chooseGaze("face");                 // the new webcam at once
    });
    return select;
  }

  markMode() {
    this.buttons?.forEach((button, index) => {
      const mode = MODES[index][0];
      button.classList.toggle("on", mode === this.mode);
      button.setAttribute("aria-pressed", String(mode === this.mode));
      button.disabled = mode === "3d" && !this.has3d;
      button.title = t(mode === "3d" && !this.has3d ? "No 3D head yet" : titleOf(MODES[index], this.who));
    });
    this.gazeButtons?.forEach((button, index) => {
      const on = GAZES[index][0] === this.gaze;
      button.title = t(titleOf(GAZES[index], this.who));
      button.classList.toggle("on", on);
      button.setAttribute("aria-pressed", String(on));
    });
  }

  async chooseGaze(gaze, active = true) {
    const body = { gaze, active, device: this.webcam ? this.webcam.device : null };
    const reply = await this.client.request("/api/avatar-photo/gaze", { method: "POST", body })
      .catch(() => null);
    if (!active) return;
    if (reply?.ok) this.gaze = reply.gaze;
    this.lastLook = null;
    this.listenPointer();
    this.markMode();
  }

  /** The pointer followed in the window that shows it (the page, or its own window out of the browser). */
  listenPointer() {
    this.pointerView?.removeEventListener("pointermove", this.onPointer);
    this.pointerView = null;
    if (this.gaze !== "pointer") return;
    this.pointerView = this.frame.ownerDocument?.defaultView || window;
    this.pointerView.addEventListener("pointermove", this.onPointer);
  }

  /** Moved to another window (its frame reloads there): the pointer followed in the new one. */
  rehome() {
    if (this.pointerView) this.listenPointer();
  }

  /** The pointer, [-1, 1] each way from the face (the picture's centre, eyes a little above it). */
  follow(event) {
    const now = performance.now();
    if (this.lastLook && now - this.lastLook.at < LOOK_MS) return;
    const box = this.frame.getBoundingClientRect();
    const x = Math.max(-1, Math.min(1, (event.clientX - box.left - box.width / 2) / (box.width / 2)));
    const y = Math.max(-1, Math.min(1, (event.clientY - box.top - box.height * 0.4) / (box.height / 2)));
    if (this.lastLook && Math.abs(x - this.lastLook.x) < LOOK_STEP && Math.abs(y - this.lastLook.y) < LOOK_STEP) return;
    this.lastLook = { x, y, at: now };
    this.client.request("/api/avatar-photo/look", { method: "POST", body: { x, y } }).catch(() => {});
  }

  async choose(mode) {
    const reply = await this.client.request("/api/avatar-photo/mode", { method: "POST", body: { mode } }).catch(() => null);
    if (reply?.mode) this.mode = reply.mode;
    this.markMode();
    this.refresh();
  }

  /** What the engine says of it ({enabled, reachable, embed_url}), or null (not the owner, or an older engine). */
  static async view(client, face = null) {
    return client.request(`/api/avatar-photo${face ? `?face=${encodeURIComponent(face)}` : ""}`).catch(() => null);
  }

  /** The <iframe> of the avatar app's avatar page. */
  static frame(embedUrl, label) {
    const frame = document.createElement("iframe");
    frame.className = "companion-photo";
    frame.src = embedUrl;
    frame.title = label;
    frame.setAttribute("allow", "autoplay");
    frame.setAttribute("referrerpolicy", "no-referrer");
    return frame;
  }

  start() {
    this.refresh();
    this.chooseGaze(this.gaze);       // the gaze again (the webcam taken again when it follows the speaker)
    clearInterval(this.timer);
    this.timer = setInterval(() => this.refresh(), REFRESH_MS);
  }

  stop() {
    clearInterval(this.timer);
    this.timer = null;
    this.pointerView?.removeEventListener("pointermove", this.onPointer);
    this.pointerView = null;
    if (this.gaze === "face") this.chooseGaze("face", false);   // the webcam released, the choice kept
    if (this.state === "speaking") this.speech(false);
  }

  refresh(cue = null) {
    const body = { ...(cue ? { cue } : {}), ...(this.face ? { face: this.face } : {}) };
    const options = Object.keys(body).length ? { method: "POST", body } : { method: "POST" };
    this.client.request("/api/avatar-photo/expression", options).catch(() => {});
  }

  speech(active) {
    this.client.request("/api/avatar-photo/speech", { method: "POST", body: { active } }).catch(() => {});
  }

  /** The voice starts: the avatar's mouth follows its levels from where the audio is now (and, named by its SHA-1,
   *  the engine adds the lips' shapes of that clip from the same moment). */
  async speakAudio(audio) {
    try {
      const data = await (await fetch(audio.currentSrc || audio.src, { credentials: "include" })).arrayBuffer();
      const id = await clipId(data);              // before decoding: decodeAudioData detaches the buffer
      this.decoder = this.decoder || new AudioContext();
      const buffer = await this.decoder.decodeAudioData(data);
      const all = levels(buffer.getChannelData(0), buffer.sampleRate);
      const from = Math.round((audio.currentTime || 0) * RATE);
      const clip = id ? { audio_id: id, at: from / RATE } : {};
      this.client.request("/api/avatar-photo/speech", { method: "POST",
        body: { active: true, levels: all.slice(from), delay: 0, ...clip } }).catch(() => {});
    } catch (_) {
      this.speech(true);              // not decodable here: the procedural mouth
    }
  }

  /** Silent (the window's switch): the mouth says `text` from its syllables, no voice (silent_speech.js). */
  speakText(text) {
    this.client.request("/api/avatar-photo/speech", { method: "POST",
      body: { active: true, levels: textLevels(text), delay: 0 } }).catch(() => {});
  }

  setState(state) {
    if (state === this.state) return;
    if (this.state === "speaking") this.speech(false);    // the voice ended (its start is speakAudio)
    this.state = state;
    this.refresh();                   // a new moment: the face as it is now
  }

  // The drawn companion's other methods: the photograph's face comes from the state, its mouth from the voice
  setLook() {}
  setExpression(expression) { this.refresh(expression); }   // another face ignores it (its state); CarlEgid's follows it
  setLevel() {}
  attachAnalyser() {}
  setMouth() {}
  resize() {}
}

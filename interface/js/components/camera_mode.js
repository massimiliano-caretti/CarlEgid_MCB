/**
 * Camera mode: CarlEgid sees what the camera sees while the user talks or types.
 *
 *  - small movable preview with on/off, switch camera, snapshot and a privacy indicator
 *  - every message sent while the camera is on carries the current frame (downscaled JPEG),
 *    or the frozen snapshot if one was taken; the engine handles it like any attached image
 *  - optional "live commentary": every N seconds, ONLY if the scene changed (cheap frame
 *    difference computed here), a frame is sent with a short implicit prompt; strictly
 *    rate-limited (also by the engine) and stopped automatically after some inactivity
 *
 * Nothing is recorded or uploaded while the camera is only on: a frame leaves the device
 * only together with a message. The camera needs a secure page (HTTPS or this computer),
 * like the microphone.
 *
 * ScreenMode is the same mode with the browser's screen capture (getDisplayMedia) as the source:
 * frames named screen_*.jpg, larger (small text; engine setting interface.screen_frame_max_px),
 * the same storage policy, snapshot and rate-limited commentary. Hidden where the browser cannot
 * share the screen (phones); stopping the share from the browser's own bar stops the mode.
 *
 * Optional highlight boxes (Settings > Camera, off by default): after a "which one / where"
 * question sent with a frame, once the answer has ended the same frame goes to /api/camera/boxes
 * (one vision call) and the boxes it returns are drawn over the frozen frame in the panel.
 */

import { t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { el, icon } from "../utils/dom.js";
import { showToast } from "./toast.js";

const CAMERA_ICONS = {
  camera: '<path d="M4 8h3l2-3h6l2 3h3v11H4z"/><circle cx="12" cy="13" r="3.5"/>',
  switchCamera: '<path d="M4 8h3l2-3h6l2 3h3v11H4z"/><path d="M9 12a3 3 0 0 1 5-2l1 1M15 14a3 3 0 0 1-5 2l-1-1"/>',
  snapshot: '<circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="4"/>',
  commentary: '<path d="M4 5h16v11H9l-5 4z"/><path d="M8 10h8"/>',
  close: '<path d="M6 6l12 12M18 6L6 18"/>',
  screen: '<rect x="3" y="4" width="18" height="12" rx="1"/><path d="M8 20h8M12 16v4"/>',
};

const FRAME_MAX_PX = 1024;               // longest side sent to the engine (it downscales again anyway)
const SCREEN_FRAME_MAX_PX = 1920;        // screens: small text needs larger frames (engine setting screen_frame_max_px)
const FRAME_QUALITY = 0.85;
const SCREEN_FRAME_QUALITY = 0.9;
const SIGNATURE_WIDTH = 32;              // tiny grey image used to tell whether the scene changed
const SIGNATURE_HEIGHT = 24;
const SCENE_CHANGE_THRESHOLD = 12;       // mean absolute difference (0-255) that counts as "the scene changed"
const COMMENTARY_INTERVALS_S = [10, 20, 30, 60, 120];
const DEFAULT_COMMENTARY_INTERVAL_S = 20;
const COMMENTARY_CHECK_MS = 1000;
const POSITION_KEY = "carlegid.cameraPanelPosition";
const SCREEN_POSITION_KEY = "carlegid.screenPanelPosition";
const BOXES_TURN_START_MS = 5000;        // highlight boxes: the turn of the message starts within this time...
const BOXES_TURN_END_MS = 10 * 60 * 1000; // ...and they are asked only after it ended (no GPU contention with the answer)
// Message sent to the model on behalf of the user: plain English, not translated (like CONTINUE_PROMPT)
export const COMMENTARY_PROMPT = "[Live camera commentary] This is the latest frame from my camera and the scene has changed. "
  + "Comment on what you see in one or two short sentences, without repeating what you already said.";
export const SCREEN_COMMENTARY_PROMPT = "[Live screen commentary] This is the latest frame of the screen I am sharing and it has changed. "
  + "Comment on it in one or two short sentences, without repeating what you already said.";

/** Mean absolute difference between two grey signatures (0-255); Infinity when there is nothing to compare. */
// Sent on behalf of the user when CarlEgid asked to look through the camera (look_through_camera): plain English
export const CAMERA_REQUEST_PROMPT = "[Camera] Here is the camera frame you asked for.";
const CAMERA_READY_TIMEOUT_MS = 8000;
const CAMERA_SETTLE_MS = 700;            // exposure / focus settle after the first frame
const TURN_END_TIMEOUT_MS = 30000;

/** Resolves when check() is true (polling), or after timeoutMs with false. */
export function waitUntil(check, timeoutMs, stepMs = 100) {
  return new Promise((resolve) => {
    const started = Date.now();
    const tick = () => {
      if (check()) resolve(true);
      else if (Date.now() - started >= timeoutMs) resolve(false);
      else setTimeout(tick, stepMs);
    };
    tick();
  });
}

/** The message that carries the frame back to CarlEgid: the prompt plus the question of the request. */
export function cameraRequestText(card) {
  const question = String(card?.question || "").trim();
  return question ? `${CAMERA_REQUEST_PROMPT} ${question}` : CAMERA_REQUEST_PROMPT;
}

export function signatureDifference(previous, current) {
  if (!previous || !current || previous.length !== current.length || !current.length) return Infinity;
  let total = 0;
  for (let i = 0; i < current.length; i += 1) total += Math.abs(previous[i] - current[i]);
  return total / current.length;
}

/** Size of a frame scaled so that its longest side is at most maxPx (never enlarged). */
export function scaledSize(width, height, maxPx) {
  const scale = Math.min(1, maxPx / Math.max(width, height, 1));
  return { width: Math.max(1, Math.round(width * scale)), height: Math.max(1, Math.round(height * scale)) };
}

/** Which device a frame attachment comes from: "screen", "camera" or "" (not a frame). */
export function frameKindOf(item) {
  if (!String(item?.origin || "").startsWith("camera")) return "";
  return String(item?.name || "").startsWith("screen_") ? "screen" : "camera";
}

/** True when the attachments already hold a frame of this device (never two frames of one device per message). */
export function hasFrameOf(attachments, kind) {
  return (attachments || []).some((item) => frameKindOf(item) === kind);
}

// "Which one / where" questions: the only ones that may ask for highlight boxes (English and Italian)
const LOCATE_PATTERN = new RegExp([
  "^\\W*which\\b", "\\bwhich (one|ones|of|is|are)\\b", "\\bwhere (is|are|was|were)\\b", "\\bwhere's\\b", "\\bshow me (where|which)\\b",
  "\\bpoint (to|at|out)\\b", "\\bhighlight\\b", "\\bcircle\\b", "\\bfind (the|my)\\b",
  "\\bqual[ei]\\b", "\\bdove (è|e'|sono|si trova|si trovano|sta|stanno)", "\\bindica(mi)?\\b",
  "\\bmostrami (dove|quale|quali)\\b", "\\bevidenzia", "\\bcerchia", "\\btrova (il|la|lo|i|gli|le|l')",
].join("|"), "i");

/** True for a "which one / where" question (highlight boxes are asked only for these). */
export function isLocateQuestion(text) {
  const value = String(text || "");
  if (!value.trim() || value.startsWith("[")) return false;      // implicit prompts (commentary, camera request)
  return LOCATE_PATTERN.test(value);
}

/** CSS position of a normalised box (0-1) over the frozen frame; null for an invalid box. */
export function boxStyle(box) {
  const values = [box?.x, box?.y, box?.w, box?.h].map((v) => (v === null || v === undefined || v === "" ? NaN : Number(v)));
  if (values.some((v) => !Number.isFinite(v) || v < 0 || v > 1) || values[2] <= 0 || values[3] <= 0) return null;
  if (values[0] + values[2] > 1.0001 || values[1] + values[3] > 1.0001) return null;
  const [x, y, w, h] = values.map((v) => `${Math.round(v * 10000) / 100}%`);
  return { left: x, top: y, width: w, height: h };
}

/** Whether this browser can share the screen (desktop browsers on a secure page). */
export function screenShareAvailable() {
  return Boolean(window.isSecureContext && navigator.mediaDevices?.getDisplayMedia);
}

/** Why the camera cannot be used here ("" when it can). */
export function cameraUnavailableReason() {
  if (!window.isSecureContext) return t("The camera needs a secure page: open CarlEgid with https:// (or from this computer).");
  if (!navigator.mediaDevices?.getUserMedia) return t("This browser does not give access to the camera.");
  return "";
}

let engineSettingsPromise = null;

/** Camera settings of the engine (defaults of the storage policy and of the live commentary). */
function engineCameraSettings(client) {
  if (!engineSettingsPromise) {
    engineSettingsPromise = client.request("/api/camera/settings").catch(() => {
      engineSettingsPromise = null;
      return { keep_frames: false, commentary_min_interval_s: 10, commentary_inactivity_s: 180, frame_max_px: FRAME_MAX_PX,
        screen_frame_max_px: SCREEN_FRAME_MAX_PX, highlight_boxes: false };
    });
  }
  return engineSettingsPromise;
}

export class CameraMode {
  /**
   * @param {{ client: EngineClient, controller: ChatController, composer: Composer, voiceOutput: VoiceOutput }} parts
   */
  constructor({ client, controller, composer, voiceOutput }) {
    Object.assign(this, { client, controller, composer, voiceOutput });
    this.stream = null;
    this.devices = [];
    this.deviceIndex = 0;
    this.facingMode = "user";
    this.snapshot = null;                // { blob, url }: frozen frame for the next message
    this.commentary = false;
    this.commentaryTimer = null;
    this.commentaryInFlight = false;
    this.lastCommentaryAt = 0;
    this.lastSignature = null;
    this.lastActivity = Date.now();
    this.signatureCanvas = document.createElement("canvas");
    this.signatureCanvas.width = SIGNATURE_WIDTH;
    this.signatureCanvas.height = SIGNATURE_HEIGHT;
    this.buildButton();
    if (!this.button) return;                     // not available in this browser (screen sharing on phones)
    // Any interaction of the user keeps the live commentary alive
    const touch = () => { this.lastActivity = Date.now(); };
    document.addEventListener("keydown", touch, { passive: true });
    document.addEventListener("pointerdown", touch, { passive: true });
    window.addEventListener("pagehide", () => this.stop());
  }

  get active() {
    return Boolean(this.stream);
  }

  /** "camera" or "screen": the device of the frames (name of the frames, upload source, implicit prompts). */
  get kind() {
    return "camera";
  }

  get commentaryPrompt() {
    return COMMENTARY_PROMPT;
  }

  get positionKey() {
    return POSITION_KEY;
  }

  /** Implicit prompts of the other mode carry their own frame: this mode adds none to them. */
  skipsText(text) {
    return text === SCREEN_COMMENTARY_PROMPT;
  }

  /** Texts of the interface (the screen mode has its own). */
  labels() {
    return {
      button: t("Camera: CarlEgid sees what your camera sees"), name: t("Camera"), buttonOn: t("Camera on: click to turn it off"),
      preview: t("Camera preview"), indicator: t("Camera on"), off: t("Turn off the camera"),
      commentary: t("Live commentary: when the scene changes, CarlEgid comments on it"),
      denied: t("Camera not allowed: enable it in the browser permissions for this site."),
      started: t("Camera on: your messages now include what the camera sees. Nothing is recorded until you send."),
    };
  }

  unavailableReason() {
    return cameraUnavailableReason();
  }

  notAvailableText(error) {
    return t("Camera not available: {error}", { error });
  }

  /** Longest side of the frames sent (the engine downscales again to its own setting). */
  get frameMaxPx() {
    return FRAME_MAX_PX;
  }

  // ------------------------------------------------------------ interface
  buildButton() {
    const labels = this.labels();
    this.button = el("button.icon-button.camera-button", {
      title: labels.button, "aria-label": labels.name, "aria-pressed": "false", "data-kind": this.kind,
      onclick: () => (this.active || this.starting ? this.stop() : this.start()),   // a click while asking cancels
    }, [icon(CAMERA_ICONS[this.kind])]);
    this.composer.micButton.before(this.button);
  }

  buildPanel() {
    const labels = this.labels();
    this.video = el("video", { autoplay: true, muted: true, playsinline: true, "aria-label": labels.preview });
    this.video.muted = true;                        // needed by the mobile browsers to play without a gesture
    this.indicator = el("span.camera-indicator", { role: "status" }, [el("span.camera-dot"), labels.indicator]);
    this.switchButton = el("button.icon-button.small", {
      title: t("Switch camera"), "aria-label": t("Switch camera"), onclick: () => this.switchCamera(),
    }, [icon(CAMERA_ICONS.switchCamera)]);
    this.snapshotButton = el("button.icon-button.small", {
      title: t("Snapshot: freeze this frame for the next message"), "aria-label": t("Snapshot"), onclick: () => this.takeSnapshot(),
    }, [icon(CAMERA_ICONS.snapshot)]);
    this.commentaryButton = el("button.icon-button.small", {
      title: labels.commentary, "aria-label": t("Live commentary"),
      "aria-pressed": "false", onclick: () => this.setCommentary(!this.commentary),
    }, [icon(CAMERA_ICONS.commentary)]);
    const offButton = el("button.icon-button.small", {
      title: labels.off, "aria-label": labels.off, onclick: () => this.stop(),
    }, [icon(CAMERA_ICONS.close)]);
    this.snapshotView = el("div.camera-snapshot", { hidden: true });
    this.highlightView = el("div.camera-highlight", { hidden: true });
    this.header = el("div.camera-header", { title: t("Drag to move") }, [this.indicator, el("span.spacer"), offButton]);
    this.panel = el(`div.camera-panel.${this.kind}-panel`, { role: "region", "aria-label": labels.name }, [
      this.header,
      el("div.camera-video-wrap", {}, [this.video]),
      this.highlightView,
      this.snapshotView,
      el("div.camera-controls", {}, [this.switchButton, this.snapshotButton, this.commentaryButton,
        el("span.camera-hint.muted", { text: t("The frame goes with your next message") })]),
    ]);
    this.enableDragging();
    document.body.append(this.panel);
    this.restorePosition();
  }

  /** The panel can be moved by dragging its header (mouse or finger); the position is remembered. */
  enableDragging() {
    let start = null;
    this.header.addEventListener("pointerdown", (event) => {
      if (event.target.closest("button")) return;
      const box = this.panel.getBoundingClientRect();
      start = { x: event.clientX - box.left, y: event.clientY - box.top };
      this.header.setPointerCapture(event.pointerId);
    });
    this.header.addEventListener("pointermove", (event) => {
      if (start) this.moveTo(event.clientX - start.x, event.clientY - start.y);
    });
    const end = () => {
      if (!start) return;
      start = null;
      try { localStorage.setItem(this.positionKey, JSON.stringify({ left: this.panel.offsetLeft, top: this.panel.offsetTop })); } catch (_) { /* optional */ }
    };
    this.header.addEventListener("pointerup", end);
    this.header.addEventListener("pointercancel", end);
    window.addEventListener("resize", () => this.panel && this.moveTo(this.panel.offsetLeft, this.panel.offsetTop));
  }

  moveTo(left, top) {
    const maxLeft = Math.max(0, window.innerWidth - this.panel.offsetWidth);
    const maxTop = Math.max(0, window.innerHeight - this.panel.offsetHeight);
    Object.assign(this.panel.style, {
      left: `${Math.min(Math.max(0, left), maxLeft)}px`, top: `${Math.min(Math.max(0, top), maxTop)}px`, right: "auto", bottom: "auto",
    });
  }

  restorePosition() {
    try {
      const saved = JSON.parse(localStorage.getItem(this.positionKey) || "null");
      if (saved) this.moveTo(saved.left, saved.top);
    } catch (_) { /* default corner */ }
  }

  updateIndicators() {
    const on = this.active;
    this.button.classList.toggle("camera-on", on);
    this.button.setAttribute("aria-pressed", String(on));
    const labels = this.labels();
    this.button.title = on ? labels.buttonOn : labels.button;
    if (!this.panel) return;
    this.panel.hidden = !on;
    this.switchButton.hidden = this.devices.length < 2;
    this.commentaryButton.classList.toggle("active", this.commentary);
    this.commentaryButton.setAttribute("aria-pressed", String(this.commentary));
    // The front camera is shown as a mirror (natural for the user); the frames sent are never mirrored
    const facing = this.stream?.getVideoTracks()[0]?.getSettings?.().facingMode;
    this.video.classList.toggle("mirrored", this.kind === "camera" && facing !== "environment");
  }

  // ------------------------------------------------------------ camera
  async start() {
    const problem = this.unavailableReason();
    if (problem) {
      showToast(problem, { error: true });
      return;
    }
    if (this.starting) return;                    // a second call while the permission prompt is open
    if (!this.panel) this.buildPanel();
    this.starting = true;
    try {
      await this.openStream();
    } catch (error) {
      if (error.cameraSuperseded) return;        // stop() (or another open) came first: it already set the state
      this.stop();
      const denied = error.name === "NotAllowedError" || error.name === "SecurityError";
      showToast(denied ? this.labels().denied : this.notAvailableText(error.message), { error: true });
      return;
    } finally {
      this.starting = false;
    }
    this.lastActivity = Date.now();
    this.updateIndicators();
    showToast(this.labels().started);
  }

  /**
   * Opens the camera. Every open and every stop() starts a new generation: a stream that arrives after the camera was
   * turned off (or after a newer open) is closed at once instead of turning the camera on behind the user's back, and
   * the awaits below never touch a stream stop() already released. Such a call ends with an error marked
   * `cameraSuperseded` (no message: the newer call owns the state).
   */
  async openStream() {
    const generation = (this.streamGeneration = (this.streamGeneration || 0) + 1);
    const superseded = () => Object.assign(new Error("camera request superseded"), { cameraSuperseded: true });
    this.stream?.getTracks().forEach((track) => track.stop());
    const stream = await this.requestStream();
    if (generation !== this.streamGeneration) {
      stream.getTracks().forEach((track) => track.stop());
      throw superseded();
    }
    this.stream = stream;
    this.stream.getVideoTracks()[0]?.addEventListener("ended", () => this.stop());   // permission revoked, device unplugged
    this.video.srcObject = this.stream;
    await this.video.play().catch(() => { /* autoplay with muted video: retried by the browser */ });
    if (generation !== this.streamGeneration) throw superseded();
    await this.afterOpen(generation, superseded);
    this.lastSignature = null;
  }

  /** The camera stream (the screen mode asks the browser for the screen instead). */
  requestStream() {
    const device = this.devices[this.deviceIndex];
    const video = device
      ? { deviceId: { exact: device.deviceId }, width: { ideal: 1280 }, height: { ideal: 720 } }
      : { facingMode: { ideal: this.facingMode }, width: { ideal: 1280 }, height: { ideal: 720 } };
    return navigator.mediaDevices.getUserMedia({ video, audio: false });
  }

  /** After the stream opened: the cameras of the device (for the switch button). */
  async afterOpen(generation, superseded) {
    // The device labels and ids are known only after the permission
    const all = await navigator.mediaDevices.enumerateDevices().catch(() => []);
    if (generation !== this.streamGeneration) throw superseded();
    this.devices = all.filter((item) => item.kind === "videoinput" && item.deviceId);
    const currentId = this.stream.getVideoTracks()[0]?.getSettings?.().deviceId;
    const index = this.devices.findIndex((item) => item.deviceId === currentId);
    if (index >= 0) this.deviceIndex = index;
  }

  /** Front/back on phones, the next webcam on computers. */
  async switchCamera() {
    if (this.devices.length < 2) return;
    this.deviceIndex = (this.deviceIndex + 1) % this.devices.length;
    this.facingMode = this.facingMode === "user" ? "environment" : "user";
    try {
      await this.openStream();
    } catch (error) {
      if (error.cameraSuperseded) return;
      showToast(t("Camera not available: {error}", { error: error.message }), { error: true });
      this.stop();
      return;
    }
    this.updateIndicators();
  }

  stop() {
    this.streamGeneration = (this.streamGeneration || 0) + 1;     // a pending open is discarded when it resolves
    this.setCommentary(false, { silent: true });
    this.stream?.getTracks().forEach((track) => track.stop());
    this.stream = null;
    if (this.video) this.video.srcObject = null;
    this.clearSnapshot();
    this.clearHighlights();
    this.updateIndicators();
  }

  // ------------------------------------------------------------ frames
  /** Current frame as a downscaled JPEG (never mirrored: it is the real scene). */
  captureBlob(maxPx = this.frameMaxPx) {
    const { videoWidth, videoHeight } = this.video || {};
    if (!this.active || !videoWidth || !videoHeight) return Promise.reject(new Error(t("the camera is not ready yet")));
    const size = scaledSize(videoWidth, videoHeight, maxPx);
    const canvas = document.createElement("canvas");
    Object.assign(canvas, size);
    canvas.getContext("2d").drawImage(this.video, 0, 0, size.width, size.height);
    return new Promise((resolve, reject) => canvas.toBlob(
      (blob) => (blob ? resolve(blob) : reject(new Error(t("the frame could not be captured")))), "image/jpeg",
      this.kind === "screen" ? SCREEN_FRAME_QUALITY : FRAME_QUALITY,
    ));
  }

  /** Tiny grey version of the current frame, to tell cheaply whether the scene changed. */
  sceneSignature() {
    if (!this.video?.videoWidth) return null;
    const context = this.signatureCanvas.getContext("2d", { willReadFrequently: true });
    context.drawImage(this.video, 0, 0, SIGNATURE_WIDTH, SIGNATURE_HEIGHT);
    const { data } = context.getImageData(0, 0, SIGNATURE_WIDTH, SIGNATURE_HEIGHT);
    const grey = new Uint8Array(SIGNATURE_WIDTH * SIGNATURE_HEIGHT);
    for (let i = 0; i < grey.length; i += 1) grey[i] = (data[i * 4] * 0.299 + data[i * 4 + 1] * 0.587 + data[i * 4 + 2] * 0.114) | 0;
    return grey;
  }

  async takeSnapshot() {
    try {
      const blob = await this.captureBlob();
      this.clearSnapshot();
      this.snapshot = { blob, url: URL.createObjectURL(blob) };
      this.snapshotView.replaceChildren(
        el("img", { src: this.snapshot.url, alt: t("Snapshot") }),
        el("span.muted", { text: t("Snapshot ready: it goes with your next message") }),
        el("button.icon-button.small", { title: t("Discard the snapshot"), "aria-label": t("Discard the snapshot"), onclick: () => this.clearSnapshot() },
          [icon(CAMERA_ICONS.close)]),
      );
      this.snapshotView.hidden = false;
    } catch (error) {
      showToast(t("Snapshot failed: {error}", { error: error.message }), { error: true });
    }
  }

  clearSnapshot() {
    if (this.snapshot) URL.revokeObjectURL(this.snapshot.url);
    this.snapshot = null;
    if (this.snapshotView) {
      this.snapshotView.hidden = true;
      this.snapshotView.replaceChildren();
    }
  }

  /** Uploads a frame as an attachment of the current chat (created if needed). */
  async uploadFrame(blob, source) {
    const conversationId = await this.controller.ensureConversation();
    const form = new FormData();
    form.append("conversation_id", conversationId);
    form.append("file", blob, `${this.kind}.jpg`);
    form.append("source", this.uploadSource(source));
    const keep = appState.get("preferences").cameraKeepFrames;
    if (keep === true || keep === false) form.append("keep", String(keep));
    return this.client.request("/api/camera/frame", { method: "POST", body: form });
  }

  /** Upload source of the engine: message / snapshot / commentary (camera), screen / screen_commentary (screen). */
  uploadSource(source) {
    if (this.kind !== "screen") return source;
    return source === "commentary" ? "screen_commentary" : "screen";
  }

  /**
   * Called by the chat controller before every message: with the camera on, the frame
   * (the snapshot if there is one, otherwise the live one) is added to the attachments.
   */
  async attachFrame(text, attachments = []) {
    if (!this.active || hasFrameOf(attachments, this.kind) || this.skipsText(text)) return attachments;
    this.lastActivity = Date.now();
    try {
      const source = this.snapshot ? "snapshot" : "message";
      const blob = this.snapshot ? this.snapshot.blob : await this.captureBlob();
      const info = await this.uploadFrame(blob, source);
      this.clearSnapshot();
      this.lastSignature = this.sceneSignature();       // the commentary starts again from what was just seen
      this.maybeHighlight(blob, text);
      return [...attachments, info];
    } catch (error) {
      showToast(t("The camera frame was not attached: {error}", { error: error.message }), { error: true });
      return attachments;
    }
  }

  /**
   * CarlEgid asked to look through the camera (live "camera_request" card): turn the camera on (the browser asks
   * its permission the first time), wait for a settled frame and for the turn to end, then send the frame with
   * the question. Only live events call this: reopening the chat never turns the camera on.
   */
  async answerRequest(card) {
    if (this.requestInFlight) return;
    this.requestInFlight = true;
    try {
      if (!this.active) await this.start();
      if (!this.active) return;                                  // start() already told the user why
      const ready = await waitUntil(() => this.video?.videoWidth > 0, CAMERA_READY_TIMEOUT_MS);
      if (!ready) {
        showToast(t("Camera not available: {error}", { error: t("the camera is not ready yet") }), { error: true });
        return;
      }
      await new Promise((resolve) => setTimeout(resolve, CAMERA_SETTLE_MS));
      await waitUntil(() => !appState.get("busy"), TURN_END_TIMEOUT_MS);
      await this.controller.send({ text: cameraRequestText(card) });   // attachFrame() adds the frame
    } finally {
      this.requestInFlight = false;
    }
  }

  // ------------------------------------------------------------ highlight boxes
  /** Whether highlight boxes are on for this user (Settings > Camera; default: the engine setting). */
  async highlightEnabled() {
    const chosen = appState.get("preferences").cameraHighlightBoxes;
    if (chosen === true || chosen === false) return chosen;
    return Boolean((await engineCameraSettings(this.client)).highlight_boxes);
  }

  /**
   * After a "which one / where" question sent with a frame: once the answer has ended, the same frame goes to the
   * engine (one vision call) and the boxes are drawn over it. Never blocks the message; no boxes = nothing shown.
   */
  async maybeHighlight(blob, text) {
    if (!isLocateQuestion(text)) return;
    try {
      if (!(await this.highlightEnabled())) return;
      const generation = (this.highlightGeneration = (this.highlightGeneration || 0) + 1);
      const conversationId = await this.controller.ensureConversation();
      await waitUntil(() => appState.get("busy"), BOXES_TURN_START_MS);
      await waitUntil(() => !appState.get("busy"), BOXES_TURN_END_MS, 250);
      if (generation !== this.highlightGeneration || !this.active) return;   // a newer question, or the mode was closed
      const form = new FormData();
      form.append("conversation_id", conversationId);
      form.append("question", text);
      form.append("source", this.kind);
      form.append("file", blob, `${this.kind}.jpg`);
      const result = await this.client.request("/api/camera/boxes", { method: "POST", body: form });
      if (generation === this.highlightGeneration && this.active && result?.boxes?.length) this.showHighlights(blob, result.boxes);
    } catch (_) {
      /* no boxes: the answer stands on its own */
    }
  }

  showHighlights(blob, boxes) {
    if (!this.highlightView) return;
    this.clearHighlights();
    this.highlightUrl = URL.createObjectURL(blob);
    const frame = el("div.camera-highlight-frame", {}, [el("img", { src: this.highlightUrl, alt: t("Frozen frame with the highlighted objects") })]);
    for (const box of boxes) {
      const style = boxStyle(box);
      if (!style) continue;
      const mark = el("div.camera-highlight-box", { title: box.label || "" }, box.label ? [el("span", { text: box.label })] : []);
      Object.assign(mark.style, style);
      frame.append(mark);
    }
    this.highlightView.replaceChildren(frame, el("button.icon-button.small.camera-highlight-close", {
      title: t("Close the highlights"), "aria-label": t("Close the highlights"), onclick: () => this.clearHighlights(),
    }, [icon(CAMERA_ICONS.close)]));
    this.highlightView.hidden = false;
  }

  clearHighlights() {
    if (this.highlightUrl) URL.revokeObjectURL(this.highlightUrl);
    this.highlightUrl = null;
    if (this.highlightView) {
      this.highlightView.hidden = true;
      this.highlightView.replaceChildren();
    }
  }

  // ------------------------------------------------------------ live commentary
  async setCommentary(enabled, { silent = false } = {}) {
    clearInterval(this.commentaryTimer);
    this.commentaryTimer = null;
    this.commentary = Boolean(enabled && this.active);
    // Turned off (or on again) while the settings load: only the latest call may start the timer
    const generation = (this.commentaryGeneration = (this.commentaryGeneration || 0) + 1);
    if (this.commentary) {
      const settings = await engineCameraSettings(this.client);
      if (generation !== this.commentaryGeneration || !this.commentary || !this.active) return;
      this.minIntervalS = settings.commentary_min_interval_s || 10;
      this.inactivityS = settings.commentary_inactivity_s || 180;
      this.lastActivity = Date.now();
      this.lastCommentaryAt = Date.now();             // the first comment comes after one interval, not at once
      this.lastSignature = this.sceneSignature();
      this.commentaryTimer = setInterval(() => this.commentaryTick(), COMMENTARY_CHECK_MS);
      if (!silent) showToast(t("Live commentary on: CarlEgid comments when the scene changes (every {seconds} s at most)", { seconds: this.commentaryInterval() }));
    } else if (!silent && enabled === false) {
      showToast(t("Live commentary off"));
    }
    this.updateIndicators();
  }

  commentaryInterval() {
    const chosen = Number(appState.get("preferences").cameraCommentaryInterval) || DEFAULT_COMMENTARY_INTERVAL_S;
    return Math.max(chosen, this.minIntervalS || 10);
  }

  /** One check per second: sends a frame only if every condition holds (strict rate limit). */
  async commentaryTick() {
    if (!this.commentary || !this.active) return;
    const now = Date.now();
    if (now - this.lastActivity > this.inactivityS * 1000) {
      this.setCommentary(false, { silent: true });
      showToast(t("Live commentary stopped after a period of inactivity"));
      return;
    }
    const idle = !appState.get("busy") && !this.voiceOutput?.speaking && !this.composer.textarea.value.trim();
    if (this.commentaryInFlight || document.hidden || !idle || now - this.lastCommentaryAt < this.commentaryInterval() * 1000) return;
    const signature = this.sceneSignature();
    if (signatureDifference(this.lastSignature, signature) < SCENE_CHANGE_THRESHOLD) return;
    this.commentaryInFlight = true;
    this.lastCommentaryAt = now;
    try {
      const info = await this.uploadFrame(await this.captureBlob(), "commentary");
      this.lastSignature = signature;
      if (this.commentary && !appState.get("busy")) await this.controller.send({ text: this.commentaryPrompt, attachments: [info] });
    } catch (_) {
      /* too frequent for the engine, or the frame failed: the next change will try again */
    } finally {
      this.commentaryInFlight = false;
    }
  }
}

/**
 * Screen sharing with voice: the camera mode with the screen (or a window / tab) the user picks in the browser's own
 * dialog as the source. Desktop browsers only: without getDisplayMedia the button is not shown at all. The browser
 * shows its own "sharing" bar; stopping the share there ends the track, which stops the mode.
 */
export class ScreenMode extends CameraMode {
  get kind() {
    return "screen";
  }

  get commentaryPrompt() {
    return SCREEN_COMMENTARY_PROMPT;
  }

  get positionKey() {
    return SCREEN_POSITION_KEY;
  }

  get frameMaxPx() {
    return this.screenMaxPx || SCREEN_FRAME_MAX_PX;
  }

  /** The camera's implicit prompts (its commentary, a look_through_camera request) never get a screen frame. */
  skipsText(text) {
    return text === COMMENTARY_PROMPT || String(text || "").startsWith(CAMERA_REQUEST_PROMPT);
  }

  labels() {
    return {
      button: t("Share screen: CarlEgid sees the screen you share"), name: t("Screen sharing"),
      buttonOn: t("Sharing the screen: click to stop"), preview: t("Shared screen preview"), indicator: t("Sharing the screen"),
      off: t("Stop sharing the screen"), commentary: t("Live commentary: when the screen changes, CarlEgid comments on it"),
      denied: t("Screen sharing not allowed or cancelled."),
      started: t("Screen shared: your messages now include what is on the shared screen. Nothing is recorded until you send."),
    };
  }

  unavailableReason() {
    return screenShareAvailable() ? "" : t("This browser cannot share the screen.");
  }

  notAvailableText(error) {
    return t("Screen sharing not available: {error}", { error });
  }

  buildButton() {
    if (screenShareAvailable()) super.buildButton();       // phones and old browsers: no button at all
  }

  start() {
    // Not awaited: the browser opens its screen picker only right after the click (user activation)
    engineCameraSettings(this.client).then((settings) => { this.screenMaxPx = settings.screen_frame_max_px || SCREEN_FRAME_MAX_PX; });
    return super.start();
  }

  requestStream() {
    // A low frame rate is enough (frames are taken only with a message); no audio
    return navigator.mediaDevices.getDisplayMedia({ video: { frameRate: { ideal: 5, max: 15 } }, audio: false });
  }

  async afterOpen() {
    this.devices = [];                                       // no "switch camera" for a screen
  }

  /** CarlEgid never opens a screen share by itself: only the user's click does. */
  async answerRequest() {}
}

/** "Camera" section of the settings: storage of the frames and frequency of the live commentary. */
export function renderCameraSettings(body, client) {
  const section = el("div.camera-settings");
  body.append(section);                       // placed at once: the engine defaults arrive shortly after
  engineCameraSettings(client).then((settings) => {
    const preferences = appState.get("preferences");
    const keep = el("input", { type: "checkbox", checked: preferences.cameraKeepFrames ?? Boolean(settings.keep_frames) });
    keep.addEventListener("change", () => appState.setPreference("cameraKeepFrames", keep.checked));
    const minimum = settings.commentary_min_interval_s || 10;
    const current = Number(preferences.cameraCommentaryInterval) || DEFAULT_COMMENTARY_INTERVAL_S;
    const interval = el("select", {}, COMMENTARY_INTERVALS_S.filter((seconds) => seconds >= minimum).map((seconds) =>
      el("option", { value: String(seconds), text: t("every {seconds} s at most", { seconds }), selected: seconds === current })));
    interval.addEventListener("change", () => appState.setPreference("cameraCommentaryInterval", Number(interval.value)));
    const boxes = el("input", { type: "checkbox", checked: preferences.cameraHighlightBoxes ?? Boolean(settings.highlight_boxes) });
    boxes.addEventListener("change", () => appState.setPreference("cameraHighlightBoxes", boxes.checked));
    section.append(
      el("h3", { text: t("Camera") }),
      el("p.muted", { text: t("With the camera on, every message you send includes the current frame. Nothing is recorded while the camera is only on.") }),
      el("label.checkbox-row", {}, [keep, t("Keep camera frames in the chat history (otherwise only a small thumbnail is kept after the answer)")]),
      el("div.form-row", {}, [el("label.form-field", {}, [t("Live commentary frequency"), interval])]),
      el("label.checkbox-row", {}, [boxes, t("Highlight boxes: when you ask which one or where something is, CarlEgid marks it on the frozen camera or screen frame (one more request to the vision model)")]),
    );
  });
}

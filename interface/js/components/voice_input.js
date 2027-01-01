/**
 * Listening from the microphone.
 *
 *  - manual mode: click to start, click to finish
 *  - automatic mode (voice conversation): the recording stops
 *    by itself after a pause of silence that follows the speech
 *
 * The recorded audio is transcribed by the engine (faster-whisper).
 * Events (this.events): "listen-start", "level" {level: RMS volume} while recording, "listen-end";
 * the animated companion uses them for its listening state.
 * The speech recognition model is downloaded only after the user's OK (D80): when the engine answers 409 (not on this
 * computer yet) the user is asked once, then the download runs and the recording is transcribed.
 */

import { t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { confirmDialog } from "./dialog.js";

const SILENCE_THRESHOLD = 0.018;   // RMS volume below which it is considered silence
const SILENCE_AFTER_SPEECH_MS = 1300;
const MAX_RECORDING_MS = 120000;
const NO_SPEECH_TIMEOUT_MS = 12000;

export class VoiceInput {
  constructor(client) {
    this.client = client;
    this.recorder = null;
    this.stream = null;
    this.audioContext = null;
    this.monitorTimer = null;
    this.starting = false;     // true while the browser asks for the microphone permission
    this.stopRequested = false;  // stop() called while starting
    this.events = new EventTarget();
  }

  get recording() {
    return Boolean(this.recorder && this.recorder.state === "recording");
  }

  /**
   * Records and returns the transcribed text.
   * @param {{autoStop:boolean, onLevel?:Function}} options
   */
  async listen({ autoStop = false } = {}) {
    if (this.starting || this.recording) return "";
    if (this.silent) throw new Error(t("the avatar's microphone is off: write instead"));   // never the microphone
    this.starting = true;
    this.stopRequested = false;
    this.discard = false;
    this.client.prepareSpeech?.();        // P2-6: the engine loads the speech model while the person speaks
    try {
      this.stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
      this.recorder = new MediaRecorder(this.stream, { mimeType: pickMimeType() });
    } catch (error) {
      this.cleanup();
      throw error;
    } finally {
      this.starting = false;
    }
    if (this.stopRequested) {                  // stopped while the permission prompt was open: nothing is recorded
      this.cleanup();
      return "";
    }
    const chunks = [];
    this.recorder.addEventListener("dataavailable", (event) => { if (event.data.size) chunks.push(event.data); });
    const stopped = new Promise((resolve) => this.recorder.addEventListener("stop", resolve, { once: true }));
    try {
      this.recorder.start(250);
      this.monitorSilence(autoStop);           // an AudioContext refused by the browser must not leave the mic open
    } catch (error) {                          // e.g. the track ended meanwhile: the microphone is released
      if (this.recording) this.recorder.stop();
      this.cleanup();
      throw error;
    }
    this.events.dispatchEvent(new CustomEvent("listen-start"));
    this.maxTimer = setTimeout(() => this.stop(), MAX_RECORDING_MS);

    await stopped;
    this.cleanup();
    if (this.discard) return "";               // the avatar's microphone turned off: what was recorded is never sent
    const blob = new Blob(chunks, { type: this.recorder.mimeType });
    if (blob.size < 2000) return "";
    const { text } = await this.transcribeAsking(blob);
    return text || "";
  }

  /** Transcribes; a missing speech model is downloaded only after the user confirms it (once). */
  async transcribeAsking(blob) {
    const conversationId = appState.get("currentConversationId") || null;   // the dictionary of its project
    try {
      return await this.client.transcribe(blob, conversationId);
    } catch (error) {
      if (error.status !== 409) throw error;
      const allowed = await confirmDialog(t("Download the speech recognition model?"),
        `${error.message} ${t("Download it now? Only this once: afterwards voice input works offline.")}`, t("Download"));
      if (!allowed) throw error;
      await this.client.downloadSpeechModel();
      return this.client.transcribe(blob, conversationId);
    }
  }

  stop() {
    if (this.starting) this.stopRequested = true;
    if (this.recording) this.recorder.stop();
  }

  /** Stops at once and throws the recording away (nothing transcribed). */
  cancel() {
    this.discard = true;
    this.stop();
  }

  /** Reports the microphone level and (autoStop) stops the recording after a pause that follows the speech. */
  monitorSilence(autoStop = true) {
    this.audioContext = new AudioContext();
    const analyser = this.audioContext.createAnalyser();
    analyser.fftSize = 2048;
    this.audioContext.createMediaStreamSource(this.stream).connect(analyser);
    const samples = new Float32Array(analyser.fftSize);
    const startedAt = performance.now();
    let heardSpeech = false;
    let silenceSince = null;
    this.monitorTimer = setInterval(() => {
      analyser.getFloatTimeDomainData(samples);
      const rms = Math.sqrt(samples.reduce((sum, value) => sum + value * value, 0) / samples.length);
      const now = performance.now();
      this.events.dispatchEvent(new CustomEvent("level", { detail: { level: rms } }));
      if (!autoStop) return;
      if (rms > SILENCE_THRESHOLD) {
        heardSpeech = true;
        silenceSince = null;
      } else if (heardSpeech) {
        silenceSince = silenceSince || now;
        if (now - silenceSince > SILENCE_AFTER_SPEECH_MS) this.stop();
      } else if (now - startedAt > NO_SPEECH_TIMEOUT_MS) {
        this.stop();
      }
    }, 100);
  }

  cleanup() {
    if (this.audioContext || this.stream) this.events.dispatchEvent(new CustomEvent("listen-end"));
    clearInterval(this.monitorTimer);
    clearTimeout(this.maxTimer);
    if (this.audioContext) this.audioContext.close();
    this.audioContext = null;
    if (this.stream) this.stream.getTracks().forEach((track) => track.stop());
    this.stream = null;
  }
}

function pickMimeType() {
  const candidates = ["audio/webm;codecs=opus", "audio/ogg;codecs=opus", "audio/webm"];
  return candidates.find((type) => window.MediaRecorder && MediaRecorder.isTypeSupported(type)) || "";
}

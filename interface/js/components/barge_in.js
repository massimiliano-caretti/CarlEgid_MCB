/**
 * Interrupting the voice by talking over it ("barge-in") during a voice conversation.
 *
 * While CarlEgid reads an answer aloud, a light loop watches the microphone level (the same RMS measure as
 * voice_input.js, on a stream with echo cancellation): when the user speaks for about 300 ms the reading stops and
 * CarlEgid listens. Nothing runs on the engine (no GPU, no transcription) until the user has actually spoken.
 *
 * The detector is adaptive, nothing is tuned for one microphone: it follows the background level of the room PLUS
 * what is left of the voice in the speakers after echo cancellation (a slow average of the frames that are not
 * speech) and fires only on a level several times above it, held for SUSTAIN_MS. With speakers the voice itself
 * leaks into the microphone, so the threshold is higher; the "headphones" switch makes it more sensitive.
 * The wake word ("CarlEgid") stays the fallback when the room is too loud for this.
 *
 * BargeInDetector: pure (level, time) -> fired, tested in node. BargeInMonitor: microphone + analyser around it.
 */

const FRAME_MS = 50;
export const BARGE_IN_PROFILES = {
  // minimum: absolute floor (voice_input.js uses 0.018 for silence); ratio: times the background level
  speakers: { minimum: 0.06, ratio: 3.0, sustainMs: 350 },
  headphones: { minimum: 0.035, ratio: 2.0, sustainMs: 300 },
};
const BACKGROUND_WEIGHT = 0.05;            // how fast the background average follows the non-speech frames
const MAX_GAP_FRAMES = 1;                  // one quieter frame inside a word does not restart the count
const WARMUP_MS = 250;                     // the first frames only learn the background (the reading just started)

export class BargeInDetector {
  constructor({ headphones = false } = {}) {
    this.profile = headphones ? BARGE_IN_PROFILES.headphones : BARGE_IN_PROFILES.speakers;
    this.reset();
  }

  reset() {
    this.background = null;
    this.startedAt = null;
    this.speechSince = null;
    this.gapFrames = 0;
  }

  get threshold() {
    return Math.max(this.profile.minimum, (this.background || 0) * this.profile.ratio);
  }

  /** One level measure at time `now` (ms); true when the user has been speaking long enough. */
  update(level, now) {
    if (this.startedAt === null) this.startedAt = now;
    const warming = now - this.startedAt < WARMUP_MS;
    if (warming || level <= this.threshold) {
      // Not speech: the background (room + echo of the voice) learns from it
      this.background = this.background === null ? level : this.background + (level - this.background) * BACKGROUND_WEIGHT;
      if (this.speechSince !== null && !warming && this.gapFrames < MAX_GAP_FRAMES) {
        this.gapFrames += 1;
        return false;
      }
      this.speechSince = null;
      this.gapFrames = 0;
      return false;
    }
    if (this.speechSince === null) this.speechSince = now;
    this.gapFrames = 0;
    return now - this.speechSince >= this.profile.sustainMs;
  }
}

export class BargeInMonitor {
  /**
   * @param {Function} onSpeech  called once when the user talks over the voice (the monitor has stopped by then)
   */
  constructor(onSpeech) {
    this.onSpeech = onSpeech;
    this.session = 0;
    this.stream = this.context = this.timer = null;
  }

  get active() {
    return Boolean(this.timer || this.starting);
  }

  async start({ headphones = false } = {}) {
    if (this.active) return;
    const session = ++this.session;
    this.starting = true;
    let stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: false } });
    } catch (_) {
      this.starting = false;                       // no microphone: the reading simply cannot be interrupted by voice
      return;
    }
    this.starting = false;
    if (session !== this.session) { stream.getTracks().forEach((track) => track.stop()); return; }
    this.stream = stream;
    this.context = new AudioContext();
    const analyser = this.context.createAnalyser();
    analyser.fftSize = 1024;
    this.context.createMediaStreamSource(stream).connect(analyser);
    const samples = new Float32Array(analyser.fftSize);
    const detector = new BargeInDetector({ headphones });
    this.timer = setInterval(() => {
      analyser.getFloatTimeDomainData(samples);
      const rms = Math.sqrt(samples.reduce((sum, value) => sum + value * value, 0) / samples.length);
      if (detector.update(rms, performance.now())) {
        this.stop();                               // the microphone is free for the listening that follows
        this.onSpeech();
      }
    }, FRAME_MS);
  }

  stop() {
    this.session += 1;
    this.starting = false;
    clearInterval(this.timer);
    this.timer = null;
    this.context?.close();
    this.stream?.getTracks().forEach((track) => track.stop());
    this.stream = this.context = null;
  }
}

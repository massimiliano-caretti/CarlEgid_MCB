/**
 * The drawn form of the companion window: a faceless sphere on a <canvas> (vector shapes only, no external assets).
 *
 * States: "idle" (slow breathing), "listening" (a ring that follows the microphone's level), "thinking" (an orbiting arc
 * and three dots), "speaking" (the sphere glows and three waves inside it follow the voice).
 *
 * The voice: attachAnalyser(analyserNode) while the speech plays; every frame its loudness and its low / mid / high bands
 * move the waves. Without an analyser, setVoice(0..1) drives them. prefers-reduced-motion stops the idle motion and the
 * travelling waves (they still open with the voice, half as much).
 */

const SIZE = 200;                 // logical drawing size (scaled to the canvas pixels)
const RADIUS = 60;
const WAVE_HALF_WIDTH = 40;
const WAVE_STEP = 4;              // one point of a wave every 4 logical pixels
const WAVES = [                   // one per band of the voice: how many bends, how fast it travels, how visible
  { bends: 1.2, speed: 0.0042, alpha: 0.95, width: 3 },
  { bends: 2.1, speed: -0.0058, alpha: 0.55, width: 2 },
  { bends: 3.4, speed: 0.0075, alpha: 0.35, width: 1.5 },
];

const clamp = (value, low, high) => Math.max(low, Math.min(high, value));
const lerp = (from, to, amount) => from + (to - from) * amount;

/** Lighter (amount > 0) or darker (amount < 0) version of a #rrggbb colour. */
export function shade(hex, amount) {
  const match = /^#?([0-9a-f]{6})$/i.exec(hex || "");
  const value = parseInt(match ? match[1] : "10a37f", 16);
  const channel = (shift) => {
    const c = (value >> shift) & 255;
    return Math.round(amount >= 0 ? c + (255 - c) * amount : c * (1 + amount));
  };
  return `rgb(${channel(16)}, ${channel(8)}, ${channel(0)})`;
}

export class CompanionAvatar {
  constructor(canvas, look = {}) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.color = "#10a37f";
    this.state = "idle";
    this.voice = { now: 0, target: 0 };
    this.level = 0;                 // microphone level while listening (0..1)
    this.analyser = null;
    this.bands = [0, 0, 0];         // low / mid / high energy of the voice
    this.frame = null;
    this.startedAt = performance.now();
    this.reducedMotion = { system: window.matchMedia?.("(prefers-reduced-motion: reduce)"), get matches() { return Boolean(this.system?.matches) || document.documentElement?.getAttribute?.("data-motion") === "reduce"; } };   // + Settings > Appearance (UNS-20)
    this.setLook(look);
    this.resize();
  }

  setLook({ color } = {}) {
    if (/^#[0-9a-f]{6}$/i.test(color || "")) this.color = color;
  }

  setState(state) {
    this.state = state;
    if (state !== "listening") this.level = 0;
  }

  setLevel(level) { this.level = clamp(level, 0, 1); }

  /** The voice's level driven by hand (0..1). */
  setVoice(level) { this.voice.target = clamp(level, 0, 1); }

  attachAnalyser(analyser) {
    this.analyser = analyser;
    this.timeData = analyser ? new Float32Array(analyser.fftSize) : null;
    this.freqData = analyser ? new Uint8Array(analyser.frequencyBinCount) : null;
    if (!analyser) this.setVoice(0);
  }

  resize() {
    const ratio = this.view.devicePixelRatio || 1;
    const width = this.canvas.clientWidth || SIZE;
    const height = this.canvas.clientHeight || SIZE;
    this.canvas.width = Math.round(width * ratio);
    this.canvas.height = Math.round(height * ratio);
    this.scale = (Math.min(width, height) / SIZE) * ratio;
    this.offsetX = (this.canvas.width - SIZE * this.scale) / 2;
    this.offsetY = (this.canvas.height - SIZE * this.scale) / 2;
  }

  /** The window showing the canvas (the page, or its own window out of the browser): its frames, never a hidden page's. */
  get view() { return this.canvas.ownerDocument?.defaultView || window; }

  start() {
    if (this.frame) return;
    const view = (this.frameView = this.view);
    // the page's clock, not the frame's time: its own window's frames count from another origin
    const tick = () => { this.renderOnce(); this.frame = view.requestAnimationFrame(tick); };
    this.frame = view.requestAnimationFrame(tick);
  }

  stop() {
    if (this.frame) this.frameView?.cancelAnimationFrame(this.frame);
    this.frame = null;
  }

  /** Moved to another window: the animation goes on with that window's frames and pixel ratio. */
  rehome() { const running = Boolean(this.frame); this.stop(); this.resize(); if (running) this.start(); }

  /** One frame. */
  renderOnce() {
    const now = performance.now();
    const reduced = Boolean(this.reducedMotion.matches);
    this.update(reduced);
    this.draw(now, reduced);
  }

  // ------------------------------------------------------------ the voice
  update(reduced) {
    if (this.analyser) {
      this.analyser.getFloatTimeDomainData(this.timeData);
      let sum = 0;
      for (const value of this.timeData) sum += value * value;
      this.setVoice((Math.sqrt(sum / this.timeData.length) - 0.012) * 7);
      this.analyser.getByteFrequencyData(this.freqData);
      this.bands = [this.band(80, 500), this.band(500, 2000), this.band(2000, 5000)];
    } else {
      if (this.state !== "speaking") this.setVoice(0);
      this.bands = this.bands.map((value) => lerp(value, this.voice.target * 0.7, 0.2));
    }
    const { voice } = this;
    voice.now = lerp(voice.now, voice.target * (reduced ? 0.5 : 1), voice.target > voice.now ? 0.55 : 0.25);
  }

  /** The mean energy of the voice between two frequencies (0..1). */
  band(fromHz, toHz) {
    const binHz = (this.analyser.context.sampleRate / 2) / this.freqData.length;
    const from = Math.floor(fromHz / binHz);
    const to = Math.min(this.freqData.length, Math.max(from + 1, Math.floor(toHz / binHz)));
    let total = 0;
    for (let i = from; i < to; i += 1) total += this.freqData[i];
    return total / Math.max(1, to - from) / 255;
  }

  // ------------------------------------------------------------ drawing
  draw(now, reduced) {
    const { ctx } = this;
    const seconds = (now - this.startedAt) / 1000;
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, this.canvas.width, this.canvas.height);
    ctx.setTransform(this.scale, 0, 0, this.scale, this.offsetX, this.offsetY);
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    if (this.state === "listening") this.drawListeningRing();
    const breath = reduced ? 0 : Math.sin(seconds * Math.PI / 2) * 0.012;
    const size = 1 + breath + this.voice.now * 0.06 + (this.state === "listening" ? this.level * 0.05 : 0);
    ctx.save();
    ctx.translate(100, 108 + (reduced ? 0 : Math.sin(seconds * 1.1) * 1.2));
    ctx.scale(size, size);
    this.drawSphere();
    this.drawWaves(now, reduced);
    if (this.state === "thinking") this.drawThinkingArc(now, reduced);
    ctx.restore();
    if (this.state === "thinking") this.drawThinkingDots(now, reduced);
  }

  drawSphere() {
    const { ctx, color } = this;
    const gradient = ctx.createRadialGradient(-18, -22, 6, 0, 0, RADIUS + 4);
    gradient.addColorStop(0, shade(color, 0.65));
    gradient.addColorStop(0.55, color);
    gradient.addColorStop(1, shade(color, -0.45));
    ctx.shadowColor = color;
    ctx.shadowBlur = 18 + this.voice.now * 22;
    ctx.beginPath();
    ctx.arc(0, 0, RADIUS, 0, Math.PI * 2);
    ctx.fillStyle = gradient;
    ctx.fill();
    ctx.shadowBlur = 0;
  }

  /** The voice inside the sphere: three waves, still and flat (then gone) when nothing is said. */
  drawWaves(now, reduced) {
    const loud = this.voice.now;
    if (loud < 0.01) return;
    const { ctx } = this;
    ctx.strokeStyle = "#fff";
    WAVES.forEach((wave, index) => {
      const height = (loud * 0.6 + this.bands[index] * 0.6) * 20;
      const phase = reduced ? 0 : now * wave.speed;
      ctx.globalAlpha = wave.alpha * Math.min(1, loud * 4);
      ctx.lineWidth = wave.width;
      ctx.beginPath();
      for (let x = -WAVE_HALF_WIDTH; x <= WAVE_HALF_WIDTH; x += WAVE_STEP) {
        const place = x / WAVE_HALF_WIDTH;                         // -1 .. 1: the wave fades towards its two ends
        const y = Math.sin(place * Math.PI * wave.bends + phase) * height * (1 - place * place);
        if (x === -WAVE_HALF_WIDTH) ctx.moveTo(x, y); else ctx.lineTo(x, y);
      }
      ctx.stroke();
    });
    ctx.globalAlpha = 1;
  }

  drawListeningRing() {
    const { ctx } = this;
    ctx.save();
    ctx.strokeStyle = shade(this.color, 0.25);
    ctx.globalAlpha = 0.35 + this.level * 0.5;
    ctx.lineWidth = 3 + this.level * 4;
    ctx.beginPath();
    ctx.arc(100, 106, 78 + this.level * 12, 0, Math.PI * 2);
    ctx.stroke();
    ctx.restore();
  }

  drawThinkingArc(now, reduced) {
    const { ctx } = this;
    const start = reduced ? -Math.PI / 2 : (now / 400) % (Math.PI * 2);
    ctx.strokeStyle = shade(this.color, 0.6);
    ctx.lineWidth = 3;
    ctx.beginPath();
    ctx.arc(0, 0, RADIUS + 10, start, start + 1.4);
    ctx.stroke();
  }

  drawThinkingDots(now, reduced) {
    const { ctx } = this;
    ctx.save();
    ctx.fillStyle = shade(this.color, 0.35);
    for (let i = 0; i < 3; i += 1) {
      const phase = reduced ? 0 : Math.sin(now / 220 - i * 0.8);
      ctx.globalAlpha = reduced ? 0.4 + 0.3 * (Math.floor(now / 500) % 3 === i) : 0.55 + 0.45 * Math.max(0, phase);
      ctx.beginPath();
      ctx.arc(150 + i * 13, 26 - Math.max(0, phase) * 5, 4.5, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.restore();
  }
}

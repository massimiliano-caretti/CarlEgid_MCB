/**
 * Animated 2D avatar of a companion, drawn on a <canvas> (vector shapes only, no external assets).
 *
 * Characters: "human" (stylised), "robot", "fox", "panda" (red panda), "orb" (abstract).
 * States:     "idle" (breathing, blinking, small head motion), "listening" (mic level ring, attentive look),
 *             "thinking" (looks up, thinking dots), "speaking" (lip sync).
 * Expressions: "neutral", "happy", "sad", "surprised", "thoughtful" (eased, never abrupt).
 *
 * Lip sync: attachAnalyser(analyserNode) while the TTS audio plays; every frame the amplitude opens the
 * mouth and the rough spectral balance shapes it (high bands -> wide "ee", low bands -> round "oo").
 * Without an analyser, setMouth(open, wide) can drive it. prefers-reduced-motion removes the idle motion
 * (breathing, head sway, bouncing) and damps the mouth.
 */

export const CHARACTERS = ["human", "robot", "fox", "panda", "orb"];

const SIZE = 200;                 // logical drawing size (scaled to the canvas pixels)
const BLINK_MS = 140;
const EXPRESSION_TARGETS = {
  neutral: { smile: 0.12, brow: 0, browTilt: 0, eyeOpen: 1, squint: 0, mouthO: 0, gazeX: 0, gazeY: 0 },
  happy: { smile: 0.85, brow: 0.15, browTilt: 0, eyeOpen: 0.9, squint: 0.4, mouthO: 0, gazeX: 0, gazeY: 0 },
  sad: { smile: -0.6, brow: -0.1, browTilt: 0.75, eyeOpen: 0.8, squint: 0, mouthO: 0, gazeX: 0, gazeY: 0.25 },
  surprised: { smile: 0, brow: 0.95, browTilt: 0, eyeOpen: 1.25, squint: 0, mouthO: 0.35, gazeX: 0, gazeY: 0 },
  thoughtful: { smile: -0.05, brow: 0.25, browTilt: -0.35, eyeOpen: 0.9, squint: 0.15, mouthO: 0, gazeX: 0.45, gazeY: -0.35 },
};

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
    this.look = { character: "orb", color: "#10a37f" };
    this.state = "idle";
    this.expression = "neutral";
    this.face = { ...EXPRESSION_TARGETS.neutral };
    this.mouth = { open: 0, wide: 0, targetOpen: 0, targetWide: 0 };
    this.level = 0;                 // microphone level while listening (0..1)
    this.analyser = null;
    this.bands = [0, 0, 0];         // low / mid / high energy of the voice (robot equaliser)
    this.blinkUntil = 0;
    this.nextBlink = performance.now() + 2000;
    this.frame = null;
    this.startedAt = performance.now();
    this.reducedMotion = { system: window.matchMedia?.("(prefers-reduced-motion: reduce)"), get matches() { return Boolean(this.system?.matches) || document.documentElement?.getAttribute?.("data-motion") === "reduce"; } };   // + Settings > Appearance (UNS-20)
    this.setLook(look);
    this.resize();
  }

  setLook({ character, color } = {}) {
    if (CHARACTERS.includes(character)) this.look.character = character;
    if (/^#[0-9a-f]{6}$/i.test(color || "")) this.look.color = color;
  }

  setState(state) {
    this.state = state;
    if (state !== "listening") this.level = 0;
  }

  setExpression(name) {
    if (EXPRESSION_TARGETS[name]) this.expression = name;
  }

  setLevel(level) { this.level = clamp(level, 0, 1); }

  /** Mouth driven by hand (0..1 open, -1 round .. +1 wide). */
  setMouth(open, wide = 0) {
    this.mouth.targetOpen = clamp(open, 0, 1);
    this.mouth.targetWide = clamp(wide, -1, 1);
  }

  attachAnalyser(analyser) {
    this.analyser = analyser;
    this.timeData = analyser ? new Float32Array(analyser.fftSize) : null;
    this.freqData = analyser ? new Uint8Array(analyser.frequencyBinCount) : null;
    if (!analyser) this.setMouth(0, 0);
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

  /** The window showing the canvas (the page, or her own window out of the browser): its frames, never a hidden page's. */
  get view() { return this.canvas.ownerDocument?.defaultView || window; }

  start() {
    if (this.frame) return;
    const view = (this.frameView = this.view);
    // the page's clock, not the frame's time: her own window's frames count from another origin
    const tick = () => { this.renderOnce(); this.frame = view.requestAnimationFrame(tick); };
    this.frame = view.requestAnimationFrame(tick);
  }

  stop() {
    if (this.frame) this.frameView?.cancelAnimationFrame(this.frame);
    this.frame = null;
  }

  /** Moved to another window: the animation goes on with that window's frames and pixel ratio. */
  rehome() { const running = Boolean(this.frame); this.stop(); this.resize(); if (running) this.start(); }

  /** One still frame (used by the previews when the animation is not running). */
  renderOnce() {
    this.update(performance.now());
    this.draw(performance.now());
  }

  // ------------------------------------------------------------ animation state
  update(now) {
    const reduced = Boolean(this.reducedMotion?.matches);
    // Lip sync from the playing audio
    if (this.analyser) {
      this.analyser.getFloatTimeDomainData(this.timeData);
      let sum = 0;
      for (const value of this.timeData) sum += value * value;
      const rms = Math.sqrt(sum / this.timeData.length);
      this.analyser.getByteFrequencyData(this.freqData);
      const binHz = (this.analyser.context.sampleRate / 2) / this.freqData.length;
      const band = (fromHz, toHz) => {
        const from = Math.floor(fromHz / binHz);
        const to = Math.max(from + 1, Math.floor(toHz / binHz));
        let total = 0;
        for (let i = from; i < to && i < this.freqData.length; i += 1) total += this.freqData[i];
        return total / (to - from) / 255;
      };
      const low = band(80, 500);
      const mid = band(500, 2000);
      const high = band(2000, 5000);
      this.bands = [low, mid, high];
      const open = clamp((rms - 0.012) * 7, 0, 1);
      const total = low + mid + high + 1e-6;
      const wide = clamp(((high + mid * 0.5) / total - 0.35) * 3, -1, 1);
      this.setMouth(open, wide);
    } else if (this.state !== "speaking") {
      this.setMouth(0, 0);
      this.bands = this.bands.map((value) => value * 0.85);
    }
    const damp = reduced ? 0.5 : 1;
    const attack = this.mouth.targetOpen > this.mouth.open ? 0.55 : 0.25;
    this.mouth.open = lerp(this.mouth.open, this.mouth.targetOpen * damp, attack);
    this.mouth.wide = lerp(this.mouth.wide, this.mouth.targetWide, 0.3);

    // Expressions ease towards their targets; thinking and listening add their own gaze
    const target = { ...EXPRESSION_TARGETS[this.expression] };
    if (this.state === "thinking") {
      target.gazeX = 0.5 * Math.sin(now / 900);
      target.gazeY = -0.55;
      target.brow = Math.max(target.brow, 0.2);
    } else if (this.state === "listening") {
      target.brow = Math.max(target.brow, 0.25 + this.level * 0.4);
      target.eyeOpen = Math.max(target.eyeOpen, 1.05);
    }
    for (const key of Object.keys(target)) this.face[key] = lerp(this.face[key], target[key], 0.08);

    // Blinking (kept with reduced motion: it is small and makes the face feel alive)
    if (now > this.nextBlink) {
      this.blinkUntil = now + BLINK_MS;
      this.nextBlink = now + 2500 + Math.random() * 3500;
      if (Math.random() < 0.15) this.nextBlink = now + BLINK_MS + 180;      // occasional double blink
    }
    const blinkLeft = this.blinkUntil - now;
    this.blink = blinkLeft > 0 ? Math.sin((1 - blinkLeft / BLINK_MS) * Math.PI) : 0;

    const seconds = (now - this.startedAt) / 1000;
    this.motion = reduced
      ? { breath: 0, x: 0, y: 0, tilt: 0, bounce: 0 }
      : {
        breath: Math.sin(seconds * Math.PI / 2) * 0.012,
        x: Math.sin(seconds * 0.7) * 2 + (this.state === "listening" ? 2 : 0),
        y: Math.sin(seconds * 1.1) * 1.2 - this.mouth.open * 2,
        tilt: Math.sin(seconds * 0.5) * 0.03 + (this.state === "listening" ? 0.06 : 0) + (this.state === "thinking" ? -0.05 : 0),
        bounce: seconds,
      };
  }

  // ------------------------------------------------------------ drawing
  draw(now) {
    const { ctx } = this;
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, this.canvas.width, this.canvas.height);
    ctx.setTransform(this.scale, 0, 0, this.scale, this.offsetX, this.offsetY);
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    if (this.state === "listening") this.drawListeningRing();
    const { breath, x, y, tilt } = this.motion;
    ctx.save();
    ctx.translate(100 + x, 108 + y);
    ctx.rotate(tilt);
    ctx.scale(1 + breath * 0.5, 1 + breath);
    const painter = PAINTERS[this.look.character] || PAINTERS.orb;
    painter(ctx, this.params(now), this.look.color);
    ctx.restore();
    if (this.state === "thinking") this.drawThinkingDots(now);
  }

  params(now) {
    return { ...this.face, blink: this.blink, mouthOpen: this.mouth.open, mouthWide: this.mouth.wide,
      bands: this.bands, state: this.state, level: this.level, now };
  }

  drawListeningRing() {
    const { ctx } = this;
    const radius = 86 + this.level * 12;
    ctx.save();
    ctx.strokeStyle = shade(this.look.color, 0.25);
    ctx.globalAlpha = 0.35 + this.level * 0.5;
    ctx.lineWidth = 3 + this.level * 4;
    ctx.beginPath();
    ctx.arc(100, 106, radius, 0, Math.PI * 2);
    ctx.stroke();
    ctx.restore();
  }

  drawThinkingDots(now) {
    const { ctx } = this;
    const reduced = Boolean(this.reducedMotion?.matches);
    ctx.save();
    ctx.fillStyle = shade(this.look.color, 0.35);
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

// ---------------------------------------------------------------------------
// Shared face parts (coordinates relative to the centre of the head)
// ---------------------------------------------------------------------------

function ellipse(ctx, x, y, rx, ry, fill) {
  ctx.beginPath();
  ctx.ellipse(x, y, Math.max(0.1, rx), Math.max(0.1, ry), 0, 0, Math.PI * 2);
  ctx.fillStyle = fill;
  ctx.fill();
}

/** Two eyes: white + iris + highlight; height follows blink, openness and squint. */
function drawEyes(ctx, p, { x = 22, y = -8, rx = 11, ry = 12, white = "#fff", iris = "#2b2b2b", irisR = 6.5, lid = null } = {}) {
  const open = clamp((1 - p.blink) * p.eyeOpen * (1 - p.squint * 0.45), 0.04, 1.4);
  for (const side of [-1, 1]) {
    const cx = side * x;
    if (open < 0.12) {             // closed: a lid line
      ctx.strokeStyle = lid || iris;
      ctx.lineWidth = 2.5;
      ctx.beginPath();
      ctx.moveTo(cx - rx, y);
      ctx.quadraticCurveTo(cx, y + 3, cx + rx, y);
      ctx.stroke();
      continue;
    }
    ellipse(ctx, cx, y, rx, ry * open, white);
    ctx.save();
    ctx.beginPath();
    ctx.ellipse(cx, y, rx, Math.max(0.1, ry * open), 0, 0, Math.PI * 2);
    ctx.clip();
    const gx = cx + p.gazeX * rx * 0.45;
    const gy = y + p.gazeY * ry * 0.45;
    ellipse(ctx, gx, gy, irisR, irisR, iris);
    ellipse(ctx, gx + irisR * 0.35, gy - irisR * 0.4, irisR * 0.32, irisR * 0.32, "rgba(255,255,255,.9)");
    ctx.restore();
    if (p.squint > 0.2) {          // happy eyes: lower lid pushed up by the cheeks
      ctx.strokeStyle = lid || "rgba(0,0,0,.35)";
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.moveTo(cx - rx * 0.9, y + ry * open * 0.75);
      ctx.quadraticCurveTo(cx, y + ry * open * 0.25, cx + rx * 0.9, y + ry * open * 0.75);
      ctx.stroke();
    }
  }
}

function drawBrows(ctx, p, { x = 22, y = -26, length = 10, color = "#333", width = 3 } = {}) {
  ctx.strokeStyle = color;
  ctx.lineWidth = width;
  for (const side of [-1, 1]) {
    const lift = p.brow * 6;
    const inner = y - lift - p.browTilt * 5 * (side === 1 || p.browTilt > 0 ? 1 : -1);
    const outer = y - lift + p.browTilt * 2;
    ctx.beginPath();
    ctx.moveTo(side * (x - length), inner);
    ctx.quadraticCurveTo(side * x, Math.min(inner, outer) - 2, side * (x + length), outer);
    ctx.stroke();
  }
}

/** Mouth: closed curve when silent; open shape whose height/width follow the voice. */
function drawMouth(ctx, p, { y = 22, width = 26, line = "#3a2020", inside = "#5a1f24", tongue = "#d9727c", teeth = true } = {}) {
  const open = clamp(p.mouthOpen + p.mouthO, 0, 1);
  const halfWidth = (width / 2) * (1 + p.mouthWide * 0.22 - Math.max(0, -p.mouthWide) * 0.15 - p.mouthO * 0.35);
  const corner = y - p.smile * 6;
  if (open < 0.06) {
    ctx.strokeStyle = line;
    ctx.lineWidth = 3;
    ctx.beginPath();
    ctx.moveTo(-halfWidth, corner);
    ctx.quadraticCurveTo(0, y + p.smile * 9, halfWidth, corner);
    ctx.stroke();
    return;
  }
  const height = 4 + open * 18;
  const outline = () => {
    ctx.beginPath();
    ctx.moveTo(-halfWidth, corner);
    ctx.quadraticCurveTo(0, y - height * 0.35 + p.smile * 3, halfWidth, corner);
    ctx.quadraticCurveTo(0, y + height + p.smile * 6, -halfWidth, corner);
    ctx.closePath();
  };
  outline();
  ctx.fillStyle = inside;
  ctx.fill();
  ctx.save();
  ctx.clip();
  if (teeth) {
    ctx.fillStyle = "rgba(255,255,255,.92)";
    ctx.fillRect(-halfWidth, y - height * 0.5, halfWidth * 2, Math.min(5, height * 0.3));
  }
  ellipse(ctx, 0, y + height * 0.85, halfWidth * 0.55, height * 0.35, tongue);
  ctx.restore();
  outline();                         // the clip above consumed the path: draw the lips on a fresh one
  ctx.strokeStyle = line;
  ctx.lineWidth = 2;
  ctx.stroke();
}

function cheeks(ctx, p, { x = 34, y = 12, color = "rgba(255,120,120,.35)" } = {}) {
  const amount = clamp(p.smile, 0, 1);
  if (amount < 0.2) return;
  ctx.globalAlpha = amount;
  ellipse(ctx, -x, y, 8, 5, color);
  ellipse(ctx, x, y, 8, 5, color);
  ctx.globalAlpha = 1;
}

// ---------------------------------------------------------------------------
// Characters
// ---------------------------------------------------------------------------

const PAINTERS = {
  human(ctx, p, color) {
    // neck and shoulders
    ellipse(ctx, 0, 92, 62, 30, shade(color, -0.25));
    ctx.fillStyle = "#e9b994";
    ctx.fillRect(-12, 50, 24, 26);
    // hair back
    ellipse(ctx, 0, -12, 60, 66, shade(color, -0.45));
    // ears and face
    ellipse(ctx, -50, 2, 8, 12, "#e2ab84");
    ellipse(ctx, 50, 2, 8, 12, "#e2ab84");
    ellipse(ctx, 0, 4, 50, 58, "#f1c6a2");
    // fringe
    ctx.fillStyle = shade(color, -0.45);
    ctx.beginPath();
    ctx.moveTo(-52, -10);
    ctx.quadraticCurveTo(-46, -66, 6, -62);
    ctx.quadraticCurveTo(48, -60, 52, -12);
    ctx.quadraticCurveTo(30, -40, -8, -36);
    ctx.quadraticCurveTo(-34, -34, -52, -10);
    ctx.fill();
    cheeks(ctx, p, { x: 30, y: 16 });
    drawEyes(ctx, p, { x: 20, y: -2, rx: 10, ry: 10, iris: shade(color, -0.55), irisR: 5.8, lid: "#7a4a2a" });
    drawBrows(ctx, p, { x: 20, y: -20, color: shade(color, -0.6) });
    // nose
    ctx.strokeStyle = "rgba(150,90,60,.6)";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(0, 4);
    ctx.quadraticCurveTo(-4, 14, 2, 16);
    ctx.stroke();
    drawMouth(ctx, p, { y: 32, width: 24, line: "#9a4a42", inside: "#6b2430" });
  },

  robot(ctx, p, color) {
    const metal = shade(color, 0.55);
    const dark = shade(color, -0.55);
    // antenna: the light blinks while thinking and glows with the voice
    ctx.strokeStyle = dark;
    ctx.lineWidth = 3;
    ctx.beginPath();
    ctx.moveTo(0, -62);
    ctx.lineTo(0, -80);
    ctx.stroke();
    const glow = p.state === "thinking" ? (Math.sin(p.now / 150) > 0 ? 1 : 0.3) : 0.4 + p.mouthOpen * 0.6;
    ctx.globalAlpha = glow;
    ellipse(ctx, 0, -84, 6, 6, color);
    ctx.globalAlpha = 1;
    // body and head
    ellipse(ctx, 0, 94, 58, 26, dark);
    ctx.fillStyle = metal;
    roundRect(ctx, -58, -62, 116, 116, 26);
    ctx.fill();
    ctx.strokeStyle = dark;
    ctx.lineWidth = 3;
    ctx.stroke();
    ellipse(ctx, -62, 0, 7, 16, dark);
    ellipse(ctx, 62, 0, 7, 16, dark);
    // visor
    ctx.fillStyle = "#14181f";
    roundRect(ctx, -44, -36, 88, 46, 16);
    ctx.fill();
    // LED eyes
    const open = clamp((1 - p.blink) * p.eyeOpen * (1 - p.squint * 0.5), 0.08, 1.3);
    ctx.fillStyle = color;
    ctx.shadowColor = color;
    ctx.shadowBlur = 10;
    for (const side of [-1, 1]) {
      const height = 18 * open;
      const gx = side * 20 + p.gazeX * 6;
      const gy = -13 + p.gazeY * 5;
      roundRect(ctx, gx - 8, gy - height / 2, 16, Math.max(2, height), 6);
      ctx.fill();
    }
    ctx.shadowBlur = 0;
    // brows as small LED dashes
    ctx.strokeStyle = shade(color, 0.3);
    ctx.lineWidth = 3;
    for (const side of [-1, 1]) {
      const y = -42 - p.brow * 4;
      ctx.beginPath();
      ctx.moveTo(side * 12, y - p.browTilt * 4);
      ctx.lineTo(side * 28, y + p.browTilt * 2);
      ctx.stroke();
    }
    // mouth: LED equaliser driven by the voice bands
    ctx.fillStyle = "#14181f";
    roundRect(ctx, -26, 22, 52, 20, 8);
    ctx.fill();
    ctx.fillStyle = color;
    const levels = [p.bands[0], p.bands[1], p.bands[2], p.bands[1], p.bands[0]];
    levels.forEach((level, index) => {
      const amount = clamp(p.mouthOpen * 0.6 + level * 0.9 + p.mouthO, 0.08, 1);
      const height = 3 + amount * 13;
      const smileOffset = -p.smile * 3 * (index === 0 || index === 4 ? 1 : index === 2 ? -0.6 : 0);
      roundRect(ctx, -22 + index * 9.4, 32 - height / 2 + smileOffset, 6.5, height, 2);
      ctx.fill();
    });
  },

  fox(ctx, p, color) {
    const fur = color;
    const furDark = shade(color, -0.35);
    const cream = "#fff4e6";
    ellipse(ctx, 0, 92, 54, 26, furDark);
    // ears (perk up while listening)
    const perk = p.state === "listening" ? -6 : 0;
    for (const side of [-1, 1]) {
      ctx.fillStyle = fur;
      ctx.beginPath();
      ctx.moveTo(side * 22, -40);
      ctx.lineTo(side * 52, -84 + perk);
      ctx.lineTo(side * 58, -24);
      ctx.closePath();
      ctx.fill();
      ctx.fillStyle = "#3a2418";
      ctx.beginPath();
      ctx.moveTo(side * 32, -40);
      ctx.lineTo(side * 50, -72 + perk);
      ctx.lineTo(side * 53, -32);
      ctx.closePath();
      ctx.fill();
    }
    // head with cheek tufts
    ctx.fillStyle = fur;
    ctx.beginPath();
    ctx.moveTo(-62, 4);
    ctx.quadraticCurveTo(-60, -52, 0, -54);
    ctx.quadraticCurveTo(60, -52, 62, 4);
    ctx.lineTo(72, 26);
    ctx.quadraticCurveTo(40, 58, 0, 62);
    ctx.quadraticCurveTo(-40, 58, -72, 26);
    ctx.closePath();
    ctx.fill();
    // white muzzle
    ctx.fillStyle = cream;
    ctx.beginPath();
    ctx.moveTo(-56, 22);
    ctx.quadraticCurveTo(-30, 2, 0, 8);
    ctx.quadraticCurveTo(30, 2, 56, 22);
    ctx.quadraticCurveTo(30, 60, 0, 62);
    ctx.quadraticCurveTo(-30, 60, -56, 22);
    ctx.fill();
    drawEyes(ctx, p, { x: 24, y: -12, rx: 9, ry: 11, white: "#fffaf0", iris: "#2a1a10", irisR: 6.5, lid: "#3a2418" });
    drawBrows(ctx, p, { x: 24, y: -30, length: 8, color: furDark, width: 3.5 });
    ellipse(ctx, 0, 16, 7, 5, "#2a1a10");
    drawMouth(ctx, p, { y: 32, width: 22, line: "#2a1a10", inside: "#5a1f24", teeth: false });
  },

  panda(ctx, p, color) {
    const fur = color;
    const furDark = shade(color, -0.45);
    const white = "#fdf7f2";
    ellipse(ctx, 0, 94, 54, 26, "#3b2a24");
    // round ears with white rims
    const perk = p.state === "listening" ? -4 : 0;
    for (const side of [-1, 1]) {
      ellipse(ctx, side * 46, -46 + perk, 20, 20, white);
      ellipse(ctx, side * 46, -45 + perk, 14, 14, furDark);
    }
    ellipse(ctx, 0, 0, 64, 56, fur);
    // white eyebrow patches and cheeks
    ellipse(ctx, -24, -32, 10, 6, white);
    ellipse(ctx, 24, -32, 10, 6, white);
    ellipse(ctx, -36, 22, 20, 18, white);
    ellipse(ctx, 36, 22, 20, 18, white);
    ellipse(ctx, 0, 30, 24, 22, white);
    // dark "tear" marks under the eyes
    ctx.fillStyle = furDark;
    for (const side of [-1, 1]) {
      ctx.beginPath();
      ctx.moveTo(side * 16, -2);
      ctx.quadraticCurveTo(side * 22, 22, side * 12, 32);
      ctx.quadraticCurveTo(side * 30, 20, side * 30, -2);
      ctx.fill();
    }
    drawEyes(ctx, p, { x: 23, y: -10, rx: 8.5, ry: 10, white: "#fffaf0", iris: "#1f140f", irisR: 6.5, lid: "#1f140f" });
    drawBrows(ctx, p, { x: 24, y: -32, length: 7, color: "rgba(80,40,30,.6)", width: 2.5 });
    ellipse(ctx, 0, 18, 8, 5.5, "#1f140f");
    drawMouth(ctx, p, { y: 34, width: 20, line: "#1f140f", inside: "#5a1f24", teeth: false });
  },

  orb(ctx, p, color) {
    const pulse = 1 + p.mouthOpen * 0.06 + (p.state === "listening" ? p.level * 0.05 : 0);
    ctx.save();
    ctx.scale(pulse, pulse);
    const gradient = ctx.createRadialGradient(-18, -22, 6, 0, 0, 64);
    gradient.addColorStop(0, shade(color, 0.65));
    gradient.addColorStop(0.55, color);
    gradient.addColorStop(1, shade(color, -0.45));
    ctx.shadowColor = color;
    ctx.shadowBlur = 18 + p.mouthOpen * 18;
    ellipse(ctx, 0, 0, 60, 60, gradient);
    ctx.shadowBlur = 0;
    // thinking: a slow orbiting arc
    if (p.state === "thinking") {
      ctx.strokeStyle = shade(color, 0.6);
      ctx.lineWidth = 3;
      ctx.beginPath();
      const start = (p.now / 400) % (Math.PI * 2);
      ctx.arc(0, 0, 70, start, start + 1.4);
      ctx.stroke();
    }
    // capsule eyes
    const open = clamp((1 - p.blink) * p.eyeOpen * (1 - p.squint * 0.5), 0.1, 1.3);
    ctx.fillStyle = "rgba(255,255,255,.95)";
    for (const side of [-1, 1]) {
      const height = 20 * open;
      roundRect(ctx, side * 18 - 5 + p.gazeX * 5, -12 - height / 2 + p.gazeY * 5 - p.brow * 3, 10, Math.max(2.5, height), 5);
      ctx.fill();
    }
    // mouth: a soft wave that opens with the voice
    const open2 = clamp(p.mouthOpen + p.mouthO, 0, 1);
    const halfWidth = 16 * (1 + p.mouthWide * 0.2);
    ctx.strokeStyle = "rgba(255,255,255,.95)";
    ctx.fillStyle = "rgba(255,255,255,.25)";
    ctx.lineWidth = 3;
    ctx.beginPath();
    ctx.moveTo(-halfWidth, 18 - p.smile * 5);
    ctx.quadraticCurveTo(0, 18 + p.smile * 8 - open2 * 6, halfWidth, 18 - p.smile * 5);
    if (open2 > 0.06) {
      ctx.quadraticCurveTo(0, 22 + open2 * 18 + p.smile * 4, -halfWidth, 18 - p.smile * 5);
      ctx.fill();
    }
    ctx.stroke();
    ctx.restore();
  },
};

function roundRect(ctx, x, y, width, height, radius) {
  const r = Math.min(radius, width / 2, height / 2);
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.arcTo(x + width, y, x + width, y + height, r);
  ctx.arcTo(x + width, y + height, x, y + height, r);
  ctx.arcTo(x, y + height, x, y, r);
  ctx.arcTo(x, y, x + width, y, r);
  ctx.closePath();
}

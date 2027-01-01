// @ts-check
/**
 * The Entity's living form (F063, interface.entity_avatar), its pure part: no DOM, no WebGL (tested with node).
 * CarlEgid has no face and no body: the form is light (a field of particles around a soft core) whose motion says
 * what CarlEgid is doing, never a feeling.
 *
 *   entityState(facts)     which state now, from what the interface knows:
 *                            speaking   its voice plays (the read-aloud audio, or the lips-only reading)
 *                            listening  the microphone records
 *                            thinking   a turn runs and no word of the answer came yet (the model starts, a tool runs)
 *                            writing    the answer's words are arriving
 *                            error      the last turn ended with an error: calm and dim, ERROR_HOLD_MS, then idle
 *                            idle       slow breathing
 *   LOOKS / lookFor(state, reduced)   the motion of each state (the numbers the renderers draw); reduced (prefers-
 *                          reduced-motion or Settings > Appearance "less motion"): almost still, no spin or swirl
 *   blendLook(...)         one look eased towards another (never an abrupt change); approach() one number
 *   envelope(...)          the voice's loudness smoothed (fast attack, slow release); rmsLevel(samples) 0..1
 *   frameInterval(...)     the time between two frames: 30 fps small, 60 large, 4 with less motion
 *   parseColor / mixColor / palette   the theme's colours (CSS variables) as 0..1 RGB for the renderers
 */

export const STATES = ["idle", "thinking", "writing", "speaking", "listening", "error"];
export const ERROR_HOLD_MS = 8000;
const TAU_S = 0.6;                       // a look reaches ~63% of the next one in this long

/**
 * @typedef {{ speaking?: boolean, listening?: boolean, busy?: boolean, streaming?: boolean, errorAt?: number,
 *             now?: number }} EntityFacts
 * @typedef {{ swirl: number, energy: number, breathe: number, breatheHz: number, spin: number, glow: number,
 *             tint: number, warm: number, inward: number, voice: number, speed: number }} EntityLook
 */

/** The state of the form. @param {EntityFacts} facts @returns {string} */
export function entityState({ speaking = false, listening = false, busy = false, streaming = false, errorAt = 0,
  now = Date.now() } = {}) {
  if (speaking) return "speaking";
  if (listening) return "listening";
  if (busy) return streaming ? "writing" : "thinking";
  if (errorAt && now - errorAt < ERROR_HOLD_MS) return "error";
  return "idle";
}

// swirl: twist of the field; energy: how far the particles leave the sphere; breathe: the slow swelling and its
// frequency; spin: turns a second (radians); glow: brightness; tint: towards the second colour; warm: towards the
// calm warning colour; inward: the field drawn in, rippling (listening); voice: how much the loudness moves it;
// speed: the field's own time
/** @type {Record<string, EntityLook>} */
export const LOOKS = {
  idle: { swirl: 0.15, energy: 0.07, breathe: 0.035, breatheHz: 0.16, spin: 0.06, glow: 0.75, tint: 0, warm: 0,
    inward: 0, voice: 0, speed: 0.35 },
  thinking: { swirl: 0.95, energy: 0.16, breathe: 0.015, breatheHz: 0.45, spin: 0.32, glow: 0.9, tint: 0.55, warm: 0,
    inward: 0, voice: 0, speed: 1.1 },
  writing: { swirl: 0.45, energy: 0.11, breathe: 0.02, breatheHz: 0.3, spin: 0.16, glow: 0.85, tint: 0.25, warm: 0,
    inward: 0, voice: 0, speed: 0.7 },
  speaking: { swirl: 0.25, energy: 0.08, breathe: 0.01, breatheHz: 0.2, spin: 0.1, glow: 0.85, tint: 0.1, warm: 0,
    inward: 0, voice: 1, speed: 0.6 },
  listening: { swirl: 0.12, energy: 0.06, breathe: 0.01, breatheHz: 0.25, spin: 0.05, glow: 0.8, tint: -0.35, warm: 0,
    inward: 1, voice: 0.8, speed: 0.5 },
  error: { swirl: 0.03, energy: 0.03, breathe: 0.02, breatheHz: 0.08, spin: 0.015, glow: 0.5, tint: 0, warm: 0.7,
    inward: 0, voice: 0, speed: 0.15 },
};
const MOTION_KEYS = ["swirl", "energy", "breathe", "spin", "inward", "voice", "speed"];

/** The look of a state; with less motion almost still (colour and brightness still tell the state). */
export function lookFor(state, reduced = false) {
  const look = { ...(LOOKS[state] || LOOKS.idle) };
  if (reduced) {
    for (const key of MOTION_KEYS) look[key] *= key === "voice" ? 0.25 : 0.1;
    look.spin = 0;
    look.swirl = 0;
  }
  return look;
}

/** A number eased towards its target over dt seconds (exponential, frame-rate independent). */
export function approach(current, target, dt, tau = TAU_S) {
  if (!(dt > 0)) return current;
  return target + (current - target) * Math.exp(-dt / tau);
}

/** A look eased towards another. @param {EntityLook} current @param {EntityLook} target @param {number} dt */
export function blendLook(current, target, dt, tau = TAU_S) {
  const next = /** @type {EntityLook} */ ({ ...target });
  for (const key of Object.keys(target)) next[key] = approach(current[key] ?? target[key], target[key], dt, tau);
  return next;
}

/** The voice's loudness smoothed: it rises fast with a syllable and falls slowly between them. */
export function envelope(previous, input, dt, attack = 0.04, release = 0.22) {
  return approach(previous, Math.max(0, Math.min(1, input)), dt, input > previous ? attack : release);
}

/** Loudness 0..1 of an analyser's time-domain samples (-1..1). @param {ArrayLike<number>} samples */
export function rmsLevel(samples, gain = 4) {
  if (!samples || !samples.length) return 0;
  let sum = 0;
  for (let index = 0; index < samples.length; index += 1) sum += samples[index] * samples[index];
  return Math.max(0, Math.min(1, Math.sqrt(sum / samples.length) * gain));
}

/** Milliseconds between two frames. */
export function frameInterval({ reduced = false, expanded = false } = {}) {
  if (reduced) return 250;
  return expanded ? 1000 / 60 : 1000 / 30;
}

/** "#rgb", "#rrggbb", "rgb(...)" or "rgba(...)" as [r, g, b] in 0..1; the fallback when unreadable. */
export function parseColor(text, fallback = [0.85, 0.51, 0.36]) {
  const value = String(text || "").trim();
  let match = /^#([0-9a-f]{3})$/i.exec(value);
  if (match) return [...match[1]].map((c) => parseInt(c + c, 16) / 255);
  match = /^#([0-9a-f]{6})/i.exec(value);
  if (match) return [0, 2, 4].map((at) => parseInt(match[1].slice(at, at + 2), 16) / 255);
  match = /^rgba?\(\s*([\d.]+)[\s,]+([\d.]+)[\s,]+([\d.]+)/i.exec(value);
  if (match) return [1, 2, 3].map((at) => Math.max(0, Math.min(255, Number(match[at]))) / 255);
  return [...fallback];
}

/** a..b at t (0..1). @param {number[]} a @param {number[]} b */
export function mixColor(a, b, t) {
  const k = Math.max(0, Math.min(1, t));
  return a.map((value, index) => value + (b[index] - value) * k);
}

/** Relative luminance of an sRGB colour (0 black .. 1 white). @param {number[]} rgb */
export function luminance(rgb) {
  const linear = rgb.map((c) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2];
}

/**
 * The form's colours from the theme's CSS variables: core (the accent), second (the strong accent, towards which
 * thinking turns), cool (listening: the accent turned towards blue), warm (the calm error: the warning colour) and
 * light (a light background: the renderers draw over it instead of adding light).
 * @param {{ accent?: string, accentStrong?: string, warning?: string, background?: string }} css
 */
export function palette({ accent = "", accentStrong = "", warning = "", background = "" } = {}) {
  const core = parseColor(accent);
  const second = parseColor(accentStrong, mixColor(core, [1, 1, 1], 0.35));
  const light = luminance(parseColor(background, [0.15, 0.15, 0.14])) > 0.4;
  const cool = mixColor(core, light ? [0.2, 0.36, 0.62] : [0.48, 0.7, 0.95], 0.65);
  return { core, second, cool, warm: parseColor(warning, [0.85, 0.63, 0.25]), light };
}

/** The colour of the field for a look (tint < 0: towards cool, > 0: towards second; warm on top). */
export function lookColor(colors, look) {
  const tinted = look.tint >= 0 ? mixColor(colors.core, colors.second, look.tint)
    : mixColor(colors.core, colors.cool, -look.tint);
  return mixColor(tinted, colors.warm, look.warm);
}

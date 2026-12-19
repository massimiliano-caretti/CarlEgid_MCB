/**
 * The Entity's living form in the top bar (F063, interface.entity_avatar; the owner, 2026-12-19: abstract, not
 * human, drawn by us in 3D): a small form of light beside the chat's title that breathes while CarlEgid waits, turns
 * while the model starts, flows while the words arrive, pulses with its voice, draws in while the microphone listens
 * and dims, calm, after an error. A click makes it large under the bar (again, Esc or a click elsewhere: small).
 * Never inside or over the chat bar.
 *
 * Loaded only when shown (companion_panel.js imports it when the switch is on, the start-up code holds only that
 * switch and a forward of the chat's events): this module, entity_state.js, the
 * 3D form (entity_form3d.js, three.js) or the 2D one (entity_form2d.js, no WebGL) and css/entity_avatar.css; with
 * no canvas at all the CSS form stays (a soft glow that breathes).
 *
 *   mountEntity(anchor, controller)   the form, placed before `anchor`, following the companion controller's voice
 *                         (its read-aloud audio through controller.routeVoice: one analyser for both), microphone and
 *                         the app's busy flag; its methods:
 *     observeChat(event)  a chat event: the answer's first word (writing), a new model call or a tool (thinking),
 *                         an error (the calm error state once the turn ends)
 *     update(facts)       the facts of entity_state.js entityState (speaking, listening, busy, streaming, errorAt)
 *     setLevel(level)     the microphone's loudness 0..1 while it records
 *     listenTo({analyser, levels})   the voice: a Web Audio AnalyserNode on the read-aloud audio, or the lips-only
 *                         reading's levels (silent_speech.js, RATE a second); nothing: silent
 *     destroy()           removed, its frames and observers stopped, its WebGL context released
 *
 * Light on the machine: at most 30 frames a second (60 while large, 4 with less motion), none while the tab is
 * hidden or the form is off screen (IntersectionObserver, visibilitychange), the pixel ratio capped at 2.
 */

import { mark, t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { RATE, textLevels } from "./silent_speech.js";
import { blendLook, entityState, envelope, frameInterval, lookColor, lookFor, palette, rmsLevel } from "./entity_state.js";

const STYLE_ID = "entity-avatar-style";
const MAX_RATIO = 2;
const LABELS = {
  idle: mark("Ready"), thinking: mark("Thinking..."), writing: mark("Writing"), speaking: mark("Speaking..."),
  listening: mark("Listening..."), error: mark("Something went wrong"),
};
const THEME_ATTRIBUTES = ["data-theme", "data-accent", "data-contrast", "data-motion", "style", "class"];
const QUIET_MS = 120;                     // between two sentences of a reading the next one starts at once: no flicker
let following = null;                     // the form that follows the app (one at a time)
appState.on("busy", (busy) => following?.onBusy(Boolean(busy)));         // once: appState has no way to unsubscribe

function loadStyle(doc) {
  if (doc.getElementById(STYLE_ID)) return;
  const link = doc.createElement("link");
  // beside this module whatever the page (the app's index.html, the companion's own page, a test page)
  Object.assign(link, { id: STYLE_ID, rel: "stylesheet", href: new URL("../../css/entity_avatar.css", import.meta.url).href });
  doc.head.append(link);
}

/** The form, before `anchor` (the chat's title in the top bar), following `controller` when given. */
export function mountEntity(anchor, controller = null, options = {}) {
  const form = new EntityAvatar(anchor, options);
  if (controller) form.follow(controller);
  return form;
}

export class EntityAvatar {
  constructor(anchor, { doc = document, view = window } = {}) {
    Object.assign(this, { doc, view });
    loadStyle(doc);
    this.canvas = doc.createElement("canvas");
    this.canvas.className = "entity-canvas";
    this.canvas.setAttribute("aria-hidden", "true");
    this.caption = doc.createElement("span");
    this.caption.className = "entity-caption";
    this.caption.setAttribute("aria-hidden", "true");
    this.stage = doc.createElement("span");
    this.stage.className = "entity-stage";
    this.stage.append(this.canvas, this.caption);
    this.root = doc.createElement("button");
    this.root.type = "button";
    this.root.className = "entity-avatar";
    this.root.setAttribute("aria-expanded", "false");
    this.root.append(this.stage);
    this.root.addEventListener("click", () => this.setExpanded(!this.expanded));
    anchor.before(this.root);
    Object.assign(this, { facts: {}, state: "", expanded: false, onScreen: true, form: null, frame: null, timer: null,
      lastFrame: -Infinity, lastTime: 0, level: 0, micLevel: 0, voice: null, destroyed: false, turn: null, unfollow: [] });
    this.reduced = this.motionReduced();
    this.look = lookFor("idle", this.reduced);
    this.readColors();
    this.observe();
    this.update({});
    this.ready = this.start();
  }

  // ------------------------------------------------------------ what it shows
  update(facts = {}) {
    this.facts = { ...facts };
    const state = entityState({ ...this.facts, now: Date.now() });
    clearTimeout(this.errorTimer);
    if (state === "error") this.errorTimer = setTimeout(() => this.update(this.facts), 1000);   // back to idle
    if (state === this.state) return;
    this.state = state;
    const label = `CarlEgid · ${t(LABELS[state])}`;
    this.root.dataset.state = state;
    this.root.setAttribute("aria-label", label);
    this.root.title = label;
    this.caption.textContent = t(LABELS[state]);
    this.wake();
  }

  /** CarlEgid's state from the companion controller's voice and microphone and from the app's busy flag. */
  follow(controller) {
    const { voiceOutput, voiceInput } = controller;
    following = this;
    this.turn = { speaking: false, listening: false, busy: Boolean(appState.get("busy")), streaming: false, errorAt: 0 };
    const set = (patch) => { Object.assign(this.turn, patch); this.update(this.turn); };
    const on = (target, type, handler) => {
      target?.addEventListener(type, handler);
      this.unfollow.push(() => target?.removeEventListener(type, handler));
    };
    const quiet = () => {
      this.listenTo({});
      clearTimeout(this.quietTimer);
      this.quietTimer = setTimeout(() => set({ speaking: false }), QUIET_MS);
    };
    on(voiceOutput?.events, "play", ({ detail = {} }) => {
      clearTimeout(this.quietTimer);
      // its audio's analyser; without one (lips only, or the audio context not running yet) the words' rhythm
      const analyser = !detail.silent && detail.audio ? controller.routeVoice?.(detail.audio) : null;
      this.listenTo(analyser ? { analyser } : { levels: textLevels(detail.text || "") });
      set({ speaking: true });
    });
    on(voiceOutput?.events, "end", quiet);
    on(voiceOutput?.events, "stop", quiet);
    on(voiceInput?.events, "listen-start", () => set({ listening: true }));
    on(voiceInput?.events, "listen-end", () => set({ listening: false }));
    on(voiceInput?.events, "level", ({ detail }) => this.setLevel(Math.min(1, (detail?.level || 0) * 12)));
    this.update(this.turn);
  }

  onBusy(busy) {
    if (busy) Object.assign(this.turn, { streaming: false, errorAt: 0 });        // a new turn: the error is over
    this.turn.busy = busy;
    this.update(this.turn);
  }

  observeChat(event) {
    const turn = this.turn;
    if (!turn) return;
    if (event?.type === "token") turn.streaming = true;
    else if (["message_start", "tool_call", "message_end"].includes(event?.type)) turn.streaming = false;
    else if (event?.type === "error") turn.errorAt = Date.now();
    else return;
    this.update(turn);
  }

  setLevel(level) {
    this.micLevel = Math.max(0, Math.min(1, Number(level) || 0));
    this.wake();
  }

  listenTo({ analyser = null, levels = null } = {}) {
    this.voice = analyser ? { analyser, samples: new Float32Array(analyser.fftSize || 1024) }
      : levels?.length ? { levels, started: this.view.performance?.now?.() ?? Date.now() } : null;
    this.wake();
  }

  setExpanded(expanded) {
    if (this.destroyed) return;
    this.expanded = Boolean(expanded);
    this.root.classList.toggle("expanded", this.expanded);
    this.root.setAttribute("aria-expanded", String(this.expanded));
    this.view.requestAnimationFrame?.(() => { this.resize(); this.wake(); });
  }

  /** The loudness now: the voice (its analyser or its levels), else the microphone, else 0. */
  inputLevel(now) {
    const voice = this.voice;
    if (voice?.analyser) {
      try {
        voice.analyser.getFloatTimeDomainData(voice.samples);
        return rmsLevel(voice.samples);
      } catch (_) { return 0; }
    }
    if (voice?.levels) return voice.levels[Math.floor(((now - voice.started) / 1000) * RATE)] || 0;
    return this.state === "listening" ? this.micLevel : 0;
  }

  // ------------------------------------------------------------ drawing
  async start() {
    try {
      const { createForm3d, loadThree } = await import("./entity_form3d.js");
      if (this.view.WebGLRenderingContext) this.form = createForm3d(this.canvas, await loadThree(this.doc));
    } catch (_) { this.form = null; }
    if (this.destroyed) return this.form?.dispose();
    if (!this.form) await this.useForm2d();
    this.root.dataset.form = this.form?.kind || "css";
    if (this.form?.kind === "3d") {
      this.canvas.addEventListener("webglcontextlost", (event) => {
        event.preventDefault();
        if (!this.destroyed) this.useForm2d();
      }, { once: true });
    }
    this.resize();
    this.wake();
  }

  /** The 2D form on a fresh canvas (one that held a WebGL context gives no 2D one); none: the CSS form. */
  async useForm2d() {
    try { this.form?.dispose(); } catch (_) { /* its context is already gone */ }
    const fresh = this.doc.createElement("canvas");
    fresh.className = "entity-canvas";
    fresh.setAttribute("aria-hidden", "true");
    this.canvas.replaceWith(fresh);
    this.canvas = fresh;
    try {
      const { createForm2d } = await import("./entity_form2d.js");
      this.form = createForm2d(fresh);
    } catch (_) { this.form = null; }
    this.root.classList.toggle("css-only", !this.form);
    this.root.dataset.form = this.form?.kind || "css";
    this.resize();
    this.wake();
  }

  resize() {
    if (!this.form) return;
    const width = this.canvas.clientWidth || 30;
    const height = this.canvas.clientHeight || width;
    this.form.resize(width, height, Math.min(MAX_RATIO, this.view.devicePixelRatio || 1));
  }

  get running() {
    return Boolean(this.form) && !this.destroyed && this.onScreen && this.doc.visibilityState !== "hidden";
  }

  /** The next frame, unless one is already asked for or nothing would be seen. */
  wake() {
    if (this.frame || this.timer || !this.running) return;
    this.frame = this.view.requestAnimationFrame((now) => this.tick(now));
  }

  tick(now) {
    this.frame = null;
    if (!this.running) return;
    const interval = frameInterval({ reduced: this.reduced, expanded: this.expanded });
    if (now - this.lastFrame >= interval - 2) {
      this.lastFrame = now;
      this.render(now);
    }
    if (interval > 100) {                         // less motion: a few frames a second, no frame loop in between
      this.timer = setTimeout(() => { this.timer = null; this.wake(); }, interval);
      return;
    }
    this.frame = this.view.requestAnimationFrame((next) => this.tick(next));
  }

  render(now) {
    const time = now / 1000;
    const dt = Math.max(0, Math.min(0.25, time - (this.lastTime || time)));
    this.lastTime = time;
    this.look = blendLook(this.look, lookFor(this.state, this.reduced), dt);
    this.level = envelope(this.level, this.inputLevel(now), dt);
    try {
      this.form.draw(this.look, this.colors, lookColor(this.colors, this.look), time, this.level);
    } catch (_) {
      this.form = null;                           // a broken context: the CSS form stays
      this.root.classList.add("css-only");
    }
  }

  readColors() {
    const style = this.view.getComputedStyle?.(this.doc.documentElement);
    const read = (name) => style?.getPropertyValue(name) || "";
    this.colors = palette({ accent: read("--accent"), accentStrong: read("--accent-strong"), warning: read("--warning"),
      background: read("--bg-app") });
  }

  motionReduced() {
    return Boolean(this.view.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches)
      || this.doc.documentElement?.getAttribute?.("data-motion") === "reduce";
  }

  // ------------------------------------------------------------ its surroundings
  observe() {
    const view = this.view;
    this.onVisibility = () => this.wake();
    this.doc.addEventListener("visibilitychange", this.onVisibility);
    this.onTheme = () => { this.readColors(); this.reduced = this.motionReduced(); this.wake(); };
    this.media = ["(prefers-color-scheme: light)", "(prefers-reduced-motion: reduce)"]
      .map((query) => view.matchMedia?.(query)).filter(Boolean);
    this.media.forEach((list) => list.addEventListener?.("change", this.onTheme));
    if (view.MutationObserver) {
      this.themeObserver = new view.MutationObserver(this.onTheme);
      this.themeObserver.observe(this.doc.documentElement, { attributes: true, attributeFilter: THEME_ATTRIBUTES });
    }
    if (view.IntersectionObserver) {
      this.screenObserver = new view.IntersectionObserver((entries) => {
        this.onScreen = entries.some((entry) => entry.isIntersecting);
        this.wake();
      });
      this.screenObserver.observe(this.root);
    }
    // its Escape, taken first (capture) and marked, so the page's own Escape does not also stop the answer
    this.onKey = (event) => {
      if (event.key !== "Escape" || !this.expanded) return;
      event.preventDefault();
      this.setExpanded(false);
    };
    this.onOutside = (event) => { if (this.expanded && !this.root.contains(event.target)) this.setExpanded(false); };
    this.doc.addEventListener("keydown", this.onKey, true);
    this.doc.addEventListener("pointerdown", this.onOutside);
    this.onResize = () => this.resize();
    view.addEventListener?.("resize", this.onResize);
  }

  destroy() {
    this.destroyed = true;
    if (following === this) following = null;
    this.unfollow.forEach((stop) => stop());
    clearTimeout(this.quietTimer);
    if (this.frame) this.view.cancelAnimationFrame?.(this.frame);
    clearTimeout(this.timer);
    clearTimeout(this.errorTimer);
    this.frame = this.timer = null;
    this.doc.removeEventListener("visibilitychange", this.onVisibility);
    this.doc.removeEventListener("keydown", this.onKey, true);
    this.doc.removeEventListener("pointerdown", this.onOutside);
    this.view.removeEventListener?.("resize", this.onResize);
    this.media.forEach((list) => list.removeEventListener?.("change", this.onTheme));
    this.themeObserver?.disconnect();
    this.screenObserver?.disconnect();
    try { this.form?.dispose(); } catch (_) { /* already released */ }
    this.form = null;
    this.root.remove();
  }
}

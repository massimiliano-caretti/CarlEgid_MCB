// @ts-check
/**
 * Live tuner (music.live_tuner, off by default): More > Media > Live tuner opens a dialog that reads the microphone
 * in this browser and shows the nearest note, how many cents it is off and a needle, while the user plays or sings.
 * music_pitch tunes a recording; this is the live counterpart, with the same YIN (audio/pitch_yin.js).
 *
 *   startLiveTuner(config)   app_shell.js imports this module only when GET /api/config says live_tuner (the switch
 *                            on): the More entry is added to the Media group, and removed when the switch goes off
 *   openTuner(options)       the dialog; the microphone starts only on the user's click (Start) and stops on Stop,
 *                            when the dialog closes or when the tab is hidden. Nothing is recorded, stored or sent:
 *                            each frame is read and dropped
 *
 * Reference A4 from music.reference_a4 (the config's live_tuner.a4), changeable in the dialog for this session.
 */

import { t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { el } from "../utils/dom.js";
import { noteOf, steady, tunerPitch } from "../audio/pitch_yin.js";
import { openDialog } from "./dialog.js";

export const ENTRY_ID = "open-live-tuner";
const STYLE_ID = "live-tuner-style";
const FRAME = 4096;                  // samples per reading: the low E of a bass (41.2 Hz) fits twice
const EVERY_MS = 80;                 // about 12 readings a second
const KEPT = 5;                      // readings in the median (a steady needle)
const REST_MS = 700;                 // no note for this long: the needle rests
export const IN_TUNE_CENTS = 5;
const ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3v10"/><circle cx="12" cy="17" r="4"/>'
  + '<path d="M5 8a9 9 0 0 1 14 0"/></svg>';

/** "in tune" within IN_TUNE_CENTS, else "flat" / "sharp". @param {number} cents */
export function tuneState(cents) {
  return Math.abs(cents) <= IN_TUNE_CENTS ? "in-tune" : cents < 0 ? "flat" : "sharp";
}

/** The needle's angle, degrees: -50..+50 cents over -60..+60. @param {number} cents */
export function needleAngle(cents) {
  return Math.max(-50, Math.min(50, cents)) * 1.2;
}

/** A4 kept inside 380..500 Hz (else the setting's value). @param {any} value @param {number} fallback */
export function referenceA4(value, fallback = 440) {
  const hz = Number(value);
  return Number.isFinite(hz) && hz >= 380 && hz <= 500 ? hz : fallback;
}

function loadStyle() {
  if (!document.head || document.getElementById?.(STYLE_ID)) return Promise.resolve();
  return new Promise((resolve) => {
    document.head.append(el("link", { id: STYLE_ID, rel: "stylesheet", href: "css/live_tuner.css", onload: resolve,
                                      onerror: resolve }));
  });
}

/**
 * @param {{a4?: number, getUserMedia?: (constraints: any) => Promise<any>, AudioContext?: any,
 *   schedule?: (run: () => void, ms: number) => any, cancel?: (id: any) => void}} [options]
 */
export async function openTuner(options = {}) {
  await Promise.all([loadStyle(), loadPageCatalog("live_tuner")]);
  const settingA4 = referenceA4(options.a4);
  const schedule = options.schedule || ((run, ms) => setTimeout(run, ms));
  const cancel = options.cancel || ((id) => clearTimeout(id));
  const getUserMedia = options.getUserMedia
    || ((constraints) => navigator.mediaDevices.getUserMedia(constraints));
  const AudioContextClass = options.AudioContext || globalThis.AudioContext || /** @type {any} */ (globalThis).webkitAudioContext;

  const noteName = el("span.tuner-note-name", { text: "–" });
  const octave = el("sub.tuner-octave", { text: "" });
  const solfege = el("div.tuner-solfege", { text: "" });
  const needle = el("div.tuner-needle", { style: "transform: rotate(0deg)" });
  const ticks = [-50, -25, -5, 0, 5, 25, 50].map((cents) => el(`div.tuner-tick${cents === 0 ? ".tuner-tick-zero" : ""}`,
    { style: `transform: rotate(${needleAngle(cents)}deg)` }));
  const gauge = el("div.tuner-gauge", { role: "img", "aria-label": t("Tuning needle") }, [...ticks, needle,
    el("div.tuner-pivot")]);
  const readout = el("div.tuner-readout", { "aria-live": "polite", text: t("Press Start, then play or sing one note") });
  const a4Input = el("input.tuner-a4", { type: "number", min: "380", max: "500", step: "0.5", value: String(settingA4),
                                         "aria-label": t("Reference A4 (Hz)") });
  const note = el("div.tuner-note", { "data-state": "rest" }, [el("div.tuner-note-line", {}, [noteName, octave]), solfege]);
  const button = el("button.button.primary", { type: "button", text: t("Start") });
  const privacy = el("p.tuner-privacy", { text: t("The sound stays in this browser: nothing is recorded or sent.") });

  /** @type {{stream: any, context: any, analyser: any, buffer: Float32Array, timer: any, readings: number[],
   *  lastHeard: number} | null} */
  let live = null;
  const show = (/** @type {string} */ state) => { note.dataset.state = state; gauge.dataset.state = state; };

  const rest = (/** @type {string} */ text) => {
    noteName.textContent = "–";
    octave.textContent = "";
    solfege.textContent = "";
    needle.style.transform = "rotate(0deg)";
    readout.textContent = text;
    show("rest");
  };

  const read = () => {
    if (!live) return;
    live.analyser.getFloatTimeDomainData(live.buffer);
    const found = tunerPitch(live.buffer, live.context.sampleRate);
    const now = Date.now();
    if (found && found.clarity >= 0.75) {
      live.readings = [...live.readings, found.hz].slice(-KEPT);
      live.lastHeard = now;
      const hz = /** @type {number} */ (steady(live.readings));
      const heard = noteOf(hz, referenceA4(a4Input.value, settingA4));
      const state = tuneState(heard.cents);
      noteName.textContent = heard.name;
      octave.textContent = String(heard.octave);
      solfege.textContent = heard.solfege;
      needle.style.transform = `rotate(${needleAngle(heard.cents)}deg)`;
      const sign = heard.cents > 0 ? "+" : "";
      const words = { "in-tune": t("in tune"), flat: t("flat: tune up"), sharp: t("sharp: tune down") }[state];
      readout.textContent = `${hz.toFixed(1)} Hz · ${sign}${heard.cents.toFixed(1)} cents · ${words}`;
      show(state);
    } else if (now - live.lastHeard > REST_MS) {
      live.readings = [];
      rest(t("Listening: play or sing one note"));
    }
    live.timer = schedule(read, EVERY_MS);
  };

  let asked = 0;                     // the current Start: a Stop or a close while the browser asks makes it stale
  let starting = false;
  const stop = () => {
    asked += 1;
    starting = false;
    if (!live) return;
    cancel(live.timer);
    for (const track of live.stream?.getTracks?.() || []) track.stop();
    live.context?.close?.();
    live = null;
    button.textContent = t("Start");
    rest(t("Press Start, then play or sing one note"));
  };

  const start = async () => {
    if (live || starting) return;
    if (!AudioContextClass) { rest(t("Microphone not available in this browser")); return; }
    const mine = ++asked;
    starting = true;
    /** @type {any} */
    let stream = null;
    const release = () => { for (const track of stream?.getTracks?.() || []) track.stop(); };
    try {
      stream = await getUserMedia({ audio: { echoCancellation: false, noiseSuppression: false,
                                                   autoGainControl: false } });
      if (mine !== asked) {          // closed or hidden meanwhile: the microphone is released at once
        release();
        return;
      }
      starting = false;
      const context = new AudioContextClass();
      const analyser = context.createAnalyser();
      analyser.fftSize = FRAME;
      context.createMediaStreamSource(stream).connect(analyser);
      live = { stream, context, analyser, buffer: new Float32Array(FRAME), timer: null, readings: [], lastHeard: 0 };
      button.textContent = t("Stop");
      rest(t("Listening: play or sing one note"));
      read();
    } catch (error) {
      release();                     // granted, but the audio could not be read
      if (mine !== asked) return;
      starting = false;
      rest(t("Microphone not available: {reason}", { reason: String(error?.message || error) }));
    }
  };

  button.addEventListener("click", () => (live ? stop() : start()));
  const onHidden = () => { if (document.hidden) stop(); };
  document.addEventListener("visibilitychange", onHidden);
  const dialog = openDialog(/** @type {any} */ ({ title: t("Live tuner"), onClose: () => {
    stop();
    document.removeEventListener("visibilitychange", onHidden);
  } }));
  dialog.dialog.classList.add("live-tuner");
  dialog.body.append(note, gauge, readout,
                     el("label.tuner-reference", {}, [el("span", { text: t("Reference A4 (Hz)") }), a4Input]), privacy);
  dialog.footer.append(button);
  return { ...dialog, start, stop, button, readout, noteName, needle };
}

let tunerA4 = 440;                   // the config's music.reference_a4, read at each config

/** The More entry while the switch is on (config.live_tuner), gone when it is off. @param {any} config */
export function startLiveTuner(config) {
  const list = document.getElementById("more-group-media-list");
  const present = document.getElementById(ENTRY_ID);
  if (!config?.live_tuner) { present?.remove(); return null; }
  tunerA4 = referenceA4(config.live_tuner.a4);
  if (present || !list) return present;
  const entry = el(`button.sidebar-link#${ENTRY_ID}`, { type: "button", html: ICON });
  const label = el("span", { text: t("Live tuner") });
  entry.append(label);
  loadPageCatalog("live_tuner").then(() => { label.textContent = t("Live tuner"); }).catch(() => {});
  entry.addEventListener("click", () => {
    openTuner({ a4: tunerA4 }).catch(() => { /* offline: nothing opens */ });
  });
  list.append(entry);
  return entry;
}

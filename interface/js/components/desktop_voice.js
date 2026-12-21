// @ts-check
/**
 * The Desktop voice (DESK-10) next to the chat's Desktop chip and its mode picker in the top bar (#desktop-voice;
 * never the composer). desktop_chip.js imports this module only when the engine's config has desktop_voice (the
 * local owner, desktop_agent.voice on) and shows it only while the chat's chip is on.
 *   microphone   push-to-talk: hold it while talking, or click once to start and once to finish. Talking while
 *                CarlEgid works silences its voice and pauses its desktop actions (the engine's barge-in) until the
 *                sentence is understood: "fermati" stops, "continua" resumes, a new request replaces the old plan
 *   continuous   only with desktop_agent.voice_continuous: the microphone stays open, each sentence found by its pauses
 *   file         an audio file heard the same way
 *   mute         nothing is listened to and CarlEgid's voice is silent
 * The words heard so far are shown live (a hint only: nothing is done before the sentence ends). A request is sent
 * as the owner's message (the chat controller's send); its answer is read aloud while it is written, unless muted.
 * The microphone is opened only while listening (and kept 20 s after a push-to-talk for the next one); no audio
 * is sent between two presses.
 */

import { currentLanguage, mark, t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { el, icon } from "../utils/dom.js";
import { ICONS } from "../utils/icons.js";
import { showToast } from "./toast.js";

const FILE_PATH = "/api/system/desktop-agent/voice/file";
const CLICK_MS = 250;                     // a press shorter than this is a click: listening until the next click
const KEEP_MIC_MS = 20000;                // the microphone closes this long after the last push-to-talk
const WHAT = {
  stop: mark("Stopped by voice: switch the Desktop chip on again to let CarlEgid act."),
  resume: mark("Going on."),
  hold: mark("Paused: say \"continua\" or press Resume."),
  noise: mark("I did not understand: nothing was done."),
  echo: mark("That was my own voice: nothing was done."),
};

/**
 * @param {any} client the EngineClient
 * @param {any} controller the ChatController (send, voiceOutput, speak)
 */
export function startDesktopVoice(client, controller) {
  const box = document.getElementById("desktop-voice");
  if (!box) return null;
  const config = () => appState.get("config")?.desktop_voice || null;
  const state = { on: false, chat: "", listening: false, toggled: false, continuous: false, muted: false,
    paused: false, caption: "", busy: false };
  /** @type {WebSocket | null} */
  let socket = null;
  /** @type {{stream: MediaStream, context: AudioContext, node: AudioWorkletNode} | null} */
  let mic = null;
  let pressedAt = 0;
  let closeTimer = 0;
  let spokeThisTurn = false;

  const mic_button = el("button.toggle-chip.desktop-voice-mic", { type: "button" });
  const continuous_button = el("button.toggle-chip.desktop-voice-continuous", { type: "button" });
  const file_button = el("button.icon-button.desktop-voice-file", { type: "button" });
  const mute_button = el("button.icon-button.desktop-voice-mute", { type: "button" });
  const resume_button = el("button.toggle-chip.desktop-voice-resume", { type: "button" });
  const caption = el("span.desktop-voice-caption", { role: "status", "aria-live": "polite" });
  const picker = el("input", { type: "file", accept: "audio/*", hidden: true });
  box.replaceChildren(mic_button, continuous_button, file_button, mute_button, resume_button, caption, picker);

  const render = () => {
    box.hidden = !(state.on && config());
    mic_button.replaceChildren(icon(ICONS.mic));
    mic_button.classList.toggle("on", state.listening);
    mic_button.setAttribute("aria-pressed", String(state.listening));
    mic_button.disabled = state.muted;
    mic_button.title = t("Talk to CarlEgid: hold to talk, or click to start and click again to finish. Talking while it works pauses it.");
    mic_button.setAttribute("aria-label", state.listening ? t("Listening: release or click to finish") : t("Talk to CarlEgid"));
    continuous_button.hidden = !config()?.continuous;
    continuous_button.classList.toggle("on", state.continuous);
    continuous_button.setAttribute("aria-pressed", String(state.continuous));
    continuous_button.textContent = t("Always listening");
    continuous_button.title = t("The microphone stays open and every sentence is heard by itself.");
    file_button.replaceChildren(icon(ICONS.file));
    file_button.title = t("Send an audio file as a spoken request");
    file_button.setAttribute("aria-label", file_button.title);
    mute_button.replaceChildren(icon(state.muted ? ICONS.speakerOff : ICONS.speaker));
    mute_button.setAttribute("aria-pressed", String(state.muted));
    mute_button.title = state.muted ? t("Muted: CarlEgid neither listens nor speaks. Click to unmute.")
      : t("Mute: CarlEgid stops listening and speaking");
    mute_button.setAttribute("aria-label", mute_button.title);
    resume_button.hidden = !state.paused;
    resume_button.textContent = t("Resume");
    resume_button.title = t("CarlEgid paused its actions while you talked: resume them");
    caption.textContent = state.caption;
  };

  // ---- the engine's socket, opened on first use
  const connect = () => new Promise((resolve, reject) => {
    if (socket && socket.readyState === WebSocket.OPEN) return resolve(socket);
    const base = (client.directUrl || client.baseUrl).replace(/^http/, "ws");
    const query = `conversation_id=${encodeURIComponent(state.chat)}&language=${encodeURIComponent(currentLanguage())}`
      + `&mode=${state.continuous ? "continuous" : "ptt"}`;
    // a WebSocket route is not in the OpenAPI document (as the wake word's): the address is written inline
    const opened = new WebSocket(client.withToken(`${base}/api/system/desktop-agent/voice?${query}`));
    opened.binaryType = "arraybuffer";
    opened.onmessage = (event) => handle(JSON.parse(event.data));
    opened.onclose = () => { if (socket === opened) { socket = null; stopListening(); } };
    opened.onerror = () => reject(new Error(t("The Desktop voice is not available.")));
    opened.onopen = () => { socket = opened; resolve(opened); };
  });
  const tell = (message) => { if (socket && socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify(message)); };

  // ---- the microphone (the wake word's 16 kHz worklet)
  const openMic = async () => {
    clearTimeout(closeTimer);
    if (mic) return mic;
    const stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, channelCount: 1 } });
    const context = new AudioContext();
    await context.audioWorklet.addModule("js/audio/pcm_worklet.js");
    const node = new AudioWorkletNode(context, "pcm-downsampler");
    context.createMediaStreamSource(stream).connect(node);
    node.port.onmessage = (event) => {
      if (state.listening && !state.muted && socket && socket.readyState === WebSocket.OPEN) socket.send(event.data);
    };
    mic = { stream, context, node };
    return mic;
  };
  const closeMic = () => {
    clearTimeout(closeTimer);
    if (!mic) return;
    mic.node.disconnect();
    mic.context.close();
    mic.stream.getTracks().forEach((track) => track.stop());
    mic = null;
  };

  const startListening = async () => {
    if (state.listening || state.muted || !state.on) return;
    controller.voiceOutput?.stop();                    // barge-in: the voice stops at once, here
    try {
      await connect();
      await openMic();
    } catch (error) {
      showToast(/** @type {Error} */ (error).message || t("Microphone not available"), { error: true });
      return;
    }
    state.listening = true;
    state.caption = t("Listening...");
    if (!state.continuous) tell({ type: "press" });
    render();
  };
  function stopListening() {
    if (!state.listening) return;
    state.listening = state.toggled = false;
    if (!state.continuous) tell({ type: "release" });
    clearTimeout(closeTimer);
    closeTimer = window.setTimeout(closeMic, state.continuous ? 0 : KEEP_MIC_MS);
    render();
  }

  // ---- what the engine says
  async function handle(event) {
    if (event.event === "speech_start" && event.silence_voice) controller.voiceOutput?.stop();
    if (event.event === "paused") state.paused = true;
    if (event.event === "resumed") state.paused = false;
    if (event.event === "partial") state.caption = event.text;
    if (event.event === "error") {
      showToast(event.message || t("The Desktop voice is not available."), { error: true });
      if (event.code === "speech_model_missing") state.caption = t("Use the microphone of the chat once to download the speech model.");
    }
    if (event.event === "final") await finished(event);
    render();
  }

  async function finished(event) {
    state.paused = Boolean(event.paused);
    if (event.decision !== "goal") {
      state.caption = WHAT[event.decision] ? t(WHAT[event.decision]) : "";
      if (event.decision === "stop") controller.voiceOutput?.stop();
      render();
      return;
    }
    state.caption = event.text;
    render();
    for (let waited = 0; appState.get("busy") && waited < 100; waited += 1) await new Promise((r) => setTimeout(r, 50));
    const aloud = Boolean(config()?.reply) && !state.muted;
    if (aloud) controller.setVoiceReplies?.({ enabled: true, count: 1 });
    spokeThisTurn = false;
    await controller.send({ text: event.text });
    if (aloud && !spokeThisTurn && !state.muted) await speakLastAnswer();   // an instant command's one line
    state.caption = "";
    render();
  }

  async function speakLastAnswer() {
    try {
      const chat = await client.conversation(state.chat);
      const messages = chat?.messages || [];
      const last = messages[messages.length - 1];
      if (last?.role === "assistant" && last.content) await controller.speak(last.content);
    } catch (_) { /* reading the answer aloud is a help: never an error */ }
  }

  // CarlEgid's own voice: the engine never takes its echo for the owner
  const voiceEvents = controller.voiceOutput?.events;
  voiceEvents?.addEventListener("play", (/** @type {any} */ event) => { spokeThisTurn = true; tell({ type: "said", text: event.detail?.text || "" }); });
  voiceEvents?.addEventListener("end", () => tell({ type: "said_end" }));

  // ---- the controls
  mic_button.addEventListener("pointerdown", (event) => {
    event.preventDefault();
    if (state.toggled) return;
    pressedAt = performance.now();
    if (state.continuous) return;
    startListening();
  });
  mic_button.addEventListener("pointerup", () => {
    if (state.continuous) {
      if (state.listening) stopListening(); else startListening();
      return;
    }
    if (state.toggled) { stopListening(); return; }
    if (performance.now() - pressedAt < CLICK_MS) { state.toggled = true; return; }    // a click: until the next one
    stopListening();
  });
  mic_button.addEventListener("keydown", (event) => {
    if (event.key !== "Enter" && event.key !== " ") return;
    event.preventDefault();
    if (state.listening) stopListening(); else { state.toggled = true; startListening(); }
  });
  continuous_button.addEventListener("click", () => {
    if (state.listening) stopListening();
    state.continuous = !state.continuous;
    tell({ type: "mode", mode: state.continuous ? "continuous" : "ptt" });
    if (state.continuous) startListening();
    render();
  });
  mute_button.addEventListener("click", () => {
    state.muted = !state.muted;
    if (state.muted) { stopListening(); closeMic(); controller.voiceOutput?.stop(); state.caption = ""; }
    tell({ type: "mute", on: state.muted });
    render();
  });
  resume_button.addEventListener("click", () => { tell({ type: "resume" }); state.paused = false; render(); });
  file_button.addEventListener("click", () => picker.click());
  picker.addEventListener("change", async () => {
    const file = picker.files?.[0];
    picker.value = "";
    if (!file || state.busy) return;
    state.busy = true;
    state.caption = t("Listening to the file...");
    render();
    try {
      const form = new FormData();
      form.append("conversation_id", state.chat);
      form.append("language", currentLanguage());
      form.append("audio", file, file.name);
      const answer = await client.request(FILE_PATH, { method: "POST", body: form });
      if (!answer?.heard) state.caption = t(WHAT.noise);
      for (const event of answer?.events || []) await handle(event);
    } catch (error) {
      showToast(/** @type {Error} */ (error).message, { error: true });
      state.caption = "";
    } finally {
      state.busy = false;
      render();
    }
  });

  render();
  return {
    /** @param {{on: boolean, chat: string}} next the chat's chip (on / off) and its id */
    update(next) {
      const changed = next.chat !== state.chat || !next.on;
      if (changed) {
        stopListening();
        closeMic();
        socket?.close();
        socket = null;
        state.paused = false;
        state.caption = "";
        state.continuous = false;
      }
      state.on = Boolean(next.on);
      state.chat = next.chat || "";
      render();
    },
    render,
  };
}

// @ts-check
/**
 * The `speech` calls of an artifact's page (carlegid.speech, engine/assistant/artifacts/runtime/bridge.py), answered for
 * artifact_bridge.js through the engine's routes (engine/api/routes/files/artifact_speech.py), where every call is
 * checked again (declared capability, the viewer's access, the owner for clone / delete / share).
 *
 *   speech.voices | speak | job | preview      GET / POST .../runtime/speech/... (speak with base, paragraphs and
 *                    paragraph: that one paragraph said again and spliced into the base audio; pronunciation: the
 *                    page's own list of words and how to say them)
 *   speech.cancel    DELETE .../speech/jobs/{id}: the viewer's own job stopped
 *   speech.record    the microphone, recorded HERE (the interface already has the microphone; the sandboxed frame keeps
 *                    its sandbox and gets no microphone): a small dialog with a timer, Stop and Cancel, at most
 *                    MAX_RECORD_S; the recording goes back to the page as a Blob (the owner only) and is kept in his
 *                    recordings folder (POST .../speech/samples)
 *   speech.samples   his voices' samples and recordings, newest first (GET .../speech/samples)
 *   speech.sample    one of them as a File (GET .../speech/samples/{id}), to clone from
 *   speech.clone     multipart {name, consent, file, engine}: the sample a Blob the page has (recorded or chosen)
 *   speech.delete | share       the owner's saved voice / the sharing decision
 *   speech.download  a generated file fetched by the interface (?format=wav|mp3) and saved: the frame cannot save files
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";

export const MAX_RECORD_S = 60;
const MIN_RECORD_S = 5;

/** @param {any} value */
function text(value) {
  return value === undefined || value === null ? "" : String(value);
}

/** @param {number} status @param {string} message */
function refusal(status, message) {
  const error = /** @type {Error & {status?: number}} */ (new Error(message));
  error.status = status;
  return error;
}

/** A saved-voice engine id, or null (the voice's own). @param {any} value */
function engine(value) {
  return ["qwen3tts", "chatterbox", "whisperspeech", "whisperspeech_medium"].indexOf(value) >= 0 ? value : null;
}

/** A number, or null. @param {any} value */
function number(value) {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

/**
 * One paragraph said again (runtime/speech.py): the audio it is spliced into, that audio's paragraphs and the index;
 * nothing when the page asks for the whole text.
 * @param {Record<string, any>} params
 */
function redo(params) {
  const spans = Array.isArray(params.paragraphs) ? params.paragraphs.slice(0, 10000)
    .map((/** @type {any} */ span) => (Array.isArray(span) ? [number(span[0]), number(span[1])] : [null, null])) : [];
  if (!params.base || !Number.isInteger(params.paragraph) || !spans.length) return {};
  return { base: text(params.base).slice(0, 64), paragraphs: spans, paragraph: params.paragraph };
}

/**
 * The page's own pronunciation list (kinds/voice.py; the engine checks every entry as the pronunciation dictionary
 * does): only the fields an entry has, at most 500; nothing when the page sends none.
 * @param {Record<string, any>} params
 */
function words(params) {
  if (!Array.isArray(params.pronunciation) || !params.pronunciation.length) return {};
  return { pronunciation: params.pronunciation.slice(0, 500).filter((/** @type {any} */ item) => item && typeof item === "object")
    .map((/** @type {any} */ item) => ({ word: text(item.word).slice(0, 80), say: text(item.say).slice(0, 200),
      whole_word: item.whole_word !== false, match_case: item.match_case === true, on: item.on !== false })) };
}

/**
 * @param {any} bridge the ArtifactBridge (call(), artifactId, shareToken, client, save)
 * @param {string} method
 * @param {Record<string, any>} params
 */
export async function speechCall(bridge, method, params) {
  const base = `/api/artifacts/${encodeURIComponent(bridge.artifactId)}/runtime`;
  switch (method) {
    case "speech.voices": return bridge.call(`${base}/speech/voices`);
    case "speech.speak":
      return bridge.call(`${base}/speech/speak`, { method: "POST", body: {
        text: text(params.text), voice: text(params.voice), speed: number(params.speed), pitch: number(params.pitch),
        exaggeration: number(params.exaggeration), cfg: number(params.cfg), language: text(params.language) || null,
        format: params.format === "mp3" ? "mp3" : "wav", engine: engine(params.engine), ...redo(params),
        ...words(params) } });
    case "speech.job": return bridge.call(`${base}/speech/jobs/${encodeURIComponent(text(params.job_id))}`);
    case "speech.cancel":
      return bridge.call(`${base}/speech/jobs/${encodeURIComponent(text(params.job_id))}`, { method: "DELETE" });
    case "speech.preview":
      return bridge.call(`${base}/speech/preview`, { method: "POST",
        body: { voice: text(params.voice), engine: engine(params.engine) } });
    case "speech.record": {
      const info = await bridge.info();
      if (!info?.viewer?.is_owner) throw refusal(403, t("Only the owner of the AppliCE can decide this"));
      const recorded = await record(number(params.max_seconds) || MAX_RECORD_S);
      await keepRecording(bridge, base, recorded);
      return recorded;
    }
    case "speech.samples": return bridge.call(`${base}/speech/samples`);
    case "speech.sample": {
      const id = text(params.id);
      if (!/^(voice|recording):[A-Za-z0-9_-]{1,80}$/.test(id)) throw refusal(404, t("Unknown audio file"));
      const { blob, name } = await fetchAudio(bridge, `${base}/speech/samples/${encodeURIComponent(id)}`, "sample.wav");
      return new File([blob], name, { type: "audio/wav" });
    }
    case "speech.clone": {
      if (!(params.sample instanceof Blob)) throw refusal(400, t("Record or choose a sample first"));
      const form = new FormData();
      form.append("name", text(params.name));
      form.append("consent", params.consent === true ? "true" : "false");
      form.append("engine", engine(params.engine) || "");
      const name = params.sample instanceof File && params.sample.name ? params.sample.name : sampleName(params.sample.type);
      form.append("file", params.sample, name);
      return bridge.call(`${base}/speech/voices`, { method: "POST", body: form });
    }
    case "speech.delete":
      return bridge.call(`${base}/speech/voices/${encodeURIComponent(text(params.name))}`, { method: "DELETE" });
    case "speech.share":
      return bridge.call(`${base}/permissions/speech`, { method: "PUT", body: { allowed: params.allowed === true } });
    case "speech.download": return download(bridge, base, text(params.asset_id), params.format === "mp3" ? "mp3" : "wav");
    default: throw refusal(400, t("Unknown call"));
  }
}

/** A file name for a recorded Blob. @param {string} type */
function sampleName(type) {
  const ext = /ogg/.test(type) ? "ogg" : /mp4|aac/.test(type) ? "m4a" : /wav/.test(type) ? "wav" : "webm";
  return `sample.${ext}`;
}

/**
 * A recording kept in the owner's recordings folder (data/voices/<user>/recordings/), so "Upload a file" offers it
 * later; a refusal (too short, folder full, offline) never loses the recording the page gets back.
 * @param {any} bridge @param {string} base @param {Blob} recorded
 */
export async function keepRecording(bridge, base, recorded) {
  try {
    const form = new FormData();
    form.append("file", recorded, sampleName(recorded.type));
    await bridge.call(`${base}/speech/samples`, { method: "POST", body: form });
  } catch (error) {
    console.warn("CarlEgid: the recording was not kept in the recordings folder", error);
  }
}

/**
 * An audio file of the engine, fetched with the viewer's session (and the share token of the link it was opened with).
 * @param {any} bridge @param {string} path @param {string} fallback the name when the answer gives none
 * @returns {Promise<{blob: Blob, name: string}>}
 */
async function fetchAudio(bridge, path, fallback) {
  const client = bridge.client;
  const headers = { ...(typeof client.authHeaders === "function" ? client.authHeaders() : {}) };
  if (bridge.shareToken) headers["X-CarlEgid-Share"] = bridge.shareToken;
  const response = await fetch(typeof client.url === "function" ? client.url(path) : path, { headers });
  if (!response.ok) {
    let message = t("Download failed ({status})", { status: response.status });
    try { message = (await response.json()).detail || message; } catch (error) { /* not JSON */ }
    throw refusal(response.status, String(message));
  }
  const blob = await response.blob();
  const named = /filename="([^"]+)"/.exec(response.headers.get("Content-Disposition") || "");
  return { blob, name: named ? named[1] : fallback };
}

/**
 * The generated audio, fetched and saved.
 * @param {any} bridge @param {string} base @param {string} assetId @param {string} format
 */
async function download(bridge, base, assetId, format) {
  const path = `${base}/speech/audio/${encodeURIComponent(assetId)}?format=${format}`;
  const { blob, name } = await fetchAudio(bridge, path, `audio.${format}`);
  bridge.save(blob, name);
  return { name, size: blob.size };
}

/** "0:07" @param {number} seconds */
function clock(seconds) {
  const whole = Math.max(0, Math.floor(seconds));
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, "0")}`;
}

/**
 * The microphone recorded in a small dialog of the interface; resolves with the Blob, rejects when cancelled.
 * @param {number} maxSeconds
 * @returns {Promise<Blob>}
 */
async function record(maxSeconds) {
  if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
    throw refusal(501, t("This browser cannot record from the microphone: choose a file instead"));
  }
  const { openDialog } = /** @type {any} */ (await import("./dialog.js"));   // dialog.js is not type-checked
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
  } catch (error) {
    throw refusal(403, t("The microphone is not available: {reason}", { reason: String(error?.message || error) }));
  }
  const limit = Math.min(MAX_RECORD_S, Math.max(MIN_RECORD_S, maxSeconds));
  return new Promise((resolve, reject) => {
    const chunks = [];
    const recorder = new MediaRecorder(stream);
    const timer = el("div.speech-record-clock", { text: clock(0), "aria-live": "polite" });
    const hint = el("p.speech-record-hint", { text: t("Read a few sentences in a quiet room, for {low} to {high} seconds.", { low: MIN_RECORD_S, high: limit }) });
    const stop = el("button.primary", { type: "button", text: t("Stop") });
    const cancel = el("button", { type: "button", text: t("Cancel") });
    let started = 0, ticking = 0, done = false;
    const finish = (/** @type {boolean} */ keep) => {
      if (done) return;
      done = true;
      clearInterval(ticking);
      recorder.onstop = () => {
        stream.getTracks().forEach((track) => track.stop());
        const seconds = (Date.now() - started) / 1000;
        if (!keep) { reject(refusal(499, t("Recording cancelled"))); return; }
        if (seconds < MIN_RECORD_S) { reject(refusal(400, t("The recording is too short: at least {low} seconds", { low: MIN_RECORD_S }))); return; }
        resolve(new Blob(chunks, { type: recorder.mimeType || "audio/webm" }));
      };
      if (recorder.state !== "inactive") recorder.stop(); else recorder.onstop(new Event("stop"));
      dialog.close();
    };
    const dialog = openDialog({ title: t("Record a voice sample"), onClose: () => finish(false) });
    dialog.body.append(hint, timer);
    dialog.footer.append(cancel, stop);
    stop.addEventListener("click", () => finish(true));
    cancel.addEventListener("click", () => finish(false));
    recorder.ondataavailable = (event) => { if (event.data && event.data.size) chunks.push(event.data); };
    recorder.start(250);
    started = Date.now();
    ticking = window.setInterval(() => {
      const seconds = (Date.now() - started) / 1000;
      timer.textContent = `${clock(seconds)} / ${clock(limit)}`;
      if (seconds >= limit) finish(true);
    }, 200);
  });
}

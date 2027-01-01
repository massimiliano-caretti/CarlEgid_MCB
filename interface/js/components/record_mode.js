/**
 * Record mode: a long recording of a meeting or a lecture in the current chat (engine/assistant/speech/recording.py).
 *
 *  - a consent notice first: recording starts only after the user confirms that everyone present knows and agrees;
 *  - the microphone is recorded in chunks of chunk_s seconds (the engine's speech.record_chunk_s): the recorder is
 *    restarted on the same stream at every chunk, so each upload is a complete audio file the engine can decode;
 *  - every chunk is transcribed by the engine in the background: the transcript grows in the dialog (polled);
 *  - Stop: the engine re-reads the audio with the accurate model only if it is already installed, then writes the
 *    notes (summary, decisions, action items, open questions) into a document artifact of the chat; a running answer
 *    keeps the model, so the notes may wait ("queued");
 *  - each action item: one click to a reminder or a calendar event, after confirming title and time;
 *  - the audio and the transcript stay in CarlEgid's data for this chat until the user deletes them here.
 * Closing the dialog while recording stops the recording (the notes are still written).
 */

import { currentLanguage, mark, t, tEngine } from "../i18n/index.js";
import { downloadBlob, el } from "../utils/dom.js";
import { openArtifact } from "./artifact_card.js";
import { confirmDialog, openDialog } from "./dialog.js";
import { showToast } from "./toast.js";

const POLL_INTERVAL_MS = 3000;
const MIN_CHUNK_BYTES = 1000;
const STATE_LABELS = {          // mark(): collected for the catalogs, translated with t() where shown
  recording: mark("Recording"),
  finishing: mark("Finishing the transcript"),
  accurate: mark("Accurate transcription"),
  queued: mark("Waiting for the model"),
  speakers: mark("Recognising the speakers"),
  notes: mark("Writing the notes"),
  done: mark("Notes ready"),
  error: mark("Something went wrong"),
};

function pickMimeType() {
  const candidates = ["audio/webm;codecs=opus", "audio/ogg;codecs=opus", "audio/webm"];
  return candidates.find((type) => window.MediaRecorder && MediaRecorder.isTypeSupported(type)) || "";
}

function clock(seconds) {
  const whole = Math.max(0, Math.floor(seconds));
  const pad = (value) => String(value).padStart(2, "0");
  return `${pad(Math.floor(whole / 3600))}:${pad(Math.floor(whole / 60) % 60)}:${pad(whole % 60)}`;
}

/** Local "YYYY-MM-DDTHH:MM" one hour from now (default time of a reminder / event). */
function inAnHour() {
  const date = new Date(Date.now() + 3600 * 1000);
  date.setMinutes(0, 0, 0);
  const pad = (value) => String(value).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

/**
 * @param {{ client: EngineClient, ensureConversation: () => Promise<string>, onOpenPreview: Function }} options
 */
export function openRecordMode({ client, ensureConversation, onOpenPreview }) {
  let recording = null;            // the engine's record ({ id, chunk_s, max_minutes, ... })
  let stream = null;
  let recorder = null;
  let active = false;
  let index = 0;
  let startedAt = 0;
  let segmentTimer = null;
  let maxTimer = null;
  let tick = null;
  let pollTimer = null;
  let closed = false;              // the dialog was closed: no more polling (the engine still writes the notes)
  const uploads = [];

  const status = el("p.record-status.muted");
  const elapsed = el("span.record-elapsed", { text: clock(0) });
  const transcript = el("div.record-transcript", { "aria-live": "polite" });
  const actionsList = el("div.record-actions");
  const extra = el("div.choice-chips");

  const { close, body, footer } = openDialog({
    title: t("Record a meeting or lecture"), wide: true,
    onClose: () => { closed = true; if (active) stop(); clearInterval(pollTimer); pollTimer = null; },
  });

  // -- consent -------------------------------------------------------------------------------------------------
  const agree = el("input", { type: "checkbox" });
  const startButton = el("button.button.primary", { text: t("Start recording"), disabled: true });
  agree.addEventListener("change", () => { startButton.disabled = !agree.checked; });
  body.append(
    el("p", { text: t("Record only when everyone present knows they are being recorded and agrees. In many places recording people without their consent is not allowed.") }),
    el("p.muted", { text: t("CarlEgid transcribes the audio on this computer while you record; at the end it writes the notes (summary, decisions, action items, open questions) in a document of this chat. Speakers are not identified.") }),
    el("p.muted", { text: t("The audio and the transcript are kept in CarlEgid's data for this chat until you delete them.") }),
    el("label.form-field.checkbox", {}, [agree, t("Everyone present knows they are being recorded and agrees")]),
  );
  footer.append(el("button.button", { text: t("Cancel"), onclick: () => close() }), startButton);
  startButton.addEventListener("click", () => start().catch((error) => {
    cleanupStream();
    showToast(error.message || String(error), { error: true });
    startButton.disabled = false;
  }));

  // -- recording -----------------------------------------------------------------------------------------------
  async function start() {
    startButton.disabled = true;
    const conversationId = await ensureConversation();
    if (closed) return;
    stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
    // The dialog closed while the browser asked for the microphone: nothing may record without the dialog on screen
    if (closed) { cleanupStream(); return; }
    recording = await client.request("/api/record/start", {
      method: "POST", body: { conversation_id: conversationId, consent: true, language: currentLanguage() },
    });
    if (closed) { cleanupStream(); return; }
    active = true;
    startedAt = performance.now();
    showRecordingView();
    recordSegment();
    tick = setInterval(() => { elapsed.textContent = clock((performance.now() - startedAt) / 1000); }, 1000);
    maxTimer = setTimeout(() => {
      showToast(t("The recording reached its maximum length and stopped"));
      stop();
    }, (recording.max_minutes || 180) * 60 * 1000);
    pollTimer = setInterval(poll, POLL_INTERVAL_MS);
  }

  function recordSegment() {
    const mimeType = pickMimeType();
    const segment = new MediaRecorder(stream, mimeType ? { mimeType } : {});
    const parts = [];
    segment.addEventListener("dataavailable", (event) => { if (event.data.size) parts.push(event.data); });
    segment.addEventListener("stop", () => {
      const blob = new Blob(parts, { type: segment.mimeType || "audio/webm" });
      const number = index;
      index += 1;
      if (blob.size >= MIN_CHUNK_BYTES) uploads.push(upload(blob, number));
      if (active) recordSegment();
      else finishUploads();
    }, { once: true });
    segment.start();
    recorder = segment;
    segmentTimer = setTimeout(() => { if (segment.state === "recording") segment.stop(); }, (recording.chunk_s || 30) * 1000);
  }

  function upload(blob, number) {
    const form = new FormData();
    form.append("audio", blob, `chunk-${number}.webm`);
    form.append("index", String(number));
    return client.request(`/api/record/${recording.id}/chunk`, { method: "POST", body: form })
      .catch((error) => showToast(t("A part of the recording was not saved: {error}", { error: error.message }), { error: true }));
  }

  function stop() {
    if (!active) return;
    active = false;
    clearTimeout(segmentTimer);
    clearTimeout(maxTimer);
    clearInterval(tick);
    if (recorder && recorder.state === "recording") recorder.stop();      // its "stop" uploads the last part
    else finishUploads();
  }

  async function finishUploads() {
    cleanupStream();
    await Promise.allSettled(uploads);
    try {
      await client.request(`/api/record/${recording.id}/stop`, { method: "POST", body: { language: currentLanguage() } });
    } catch (error) {
      showToast(error.message, { error: true });
    }
    poll();
  }

  function cleanupStream() {
    if (stream) stream.getTracks().forEach((track) => track.stop());
    stream = null;
  }

  // -- views ---------------------------------------------------------------------------------------------------
  function showRecordingView() {
    body.replaceChildren(el("div.record-header", {}, [el("span.record-dot"), elapsed, status]), transcript, actionsList, extra);
    footer.replaceChildren(el("button.button.danger", { text: t("Stop"), onclick: () => stop() }));
    status.textContent = t(STATE_LABELS.recording);
  }

  async function poll() {
    if (!recording || closed) return;
    let state;
    try {
      state = await client.request(`/api/record/${recording.id}`);
    } catch (error) {
      return;                      // a missed poll: the next one tries again
    }
    if (closed) return;
    render(state);
    if (!active && ["done", "error"].includes(state.state)) {
      clearInterval(pollTimer);
      pollTimer = null;
    } else if (!active && !pollTimer) {
      pollTimer = setInterval(poll, POLL_INTERVAL_MS);
    }
  }

  function render(state) {
    const detail = state.detail ? tEngine(state.detail, state.detail_key, state.detail_params) : "";
    status.textContent = [t(STATE_LABELS[state.state] || state.state), detail].filter(Boolean).join(" · ");
    transcript.replaceChildren(...(state.chunks || []).map((chunk) => el(`p.record-chunk.${chunk.status}`, {
      text: chunk.status === "pending" ? "…" : (chunk.text || (chunk.status === "error" ? t("(not transcribed)") : "")),
    })));
    transcript.scrollTop = transcript.scrollHeight;
    if (active) return;
    footer.replaceChildren(el("button.button", { text: t("Close"), onclick: () => close() }));
    if (state.state === "error") {
      status.textContent = `${t(STATE_LABELS.error)}: ${tEngine(state.error, state.error_key, state.error_params)}`;
      footer.prepend(el("button.button.primary", { text: t("Write the notes again"), onclick: () => retry() }));
    }
    if (state.state === "done" || state.state === "error") renderEnd(state);
  }

  async function retry() {
    try {
      await client.request(`/api/record/${recording.id}/stop`, { method: "POST", body: { language: currentLanguage() } });
      poll();
    } catch (error) {
      showToast(error.message, { error: true });
    }
  }

  function renderEnd(state) {
    if (state.state === "done" && state.error) status.textContent = tEngine(state.error, state.error_key, state.error_params);
    const buttons = [];
    if (state.artifact_id || state.document_id) {
      const title = state.document_title || t("Notes");
      buttons.push(el("button.choice-chip", { text: t("Open the notes"), onclick: () => {
        if (state.artifact_id) openArtifact(client, String(state.artifact_id));
        // a recording of before: its notes were a canvas document, copied into a document artifact (canvas_retired.js)
        else onOpenPreview?.({ id: `record-${state.id}`, kind: "preview", preview_kind: "document", document_id: state.document_id, name: title, title });
        close();
      } }));
    }
    buttons.push(
      el("button.choice-chip", { text: t("Listen with the transcript"), onclick: () => {
        import("./record_player.js").then((m) => m.openRecordPlayer(client, recording.id)).catch(() => {});
      } }),
      el("button.choice-chip", { text: t("Download the transcript"), onclick: () => downloadTranscript() }),
      el("button.choice-chip", { text: t("Delete the recording"), onclick: () => deleteRecording() }),
    );
    // Speaker labels (speech.record_speakers): who was recognised, or why not (install hints in English from the engine)
    if ((state.speakers || []).length) {
      buttons.push(el("p.muted", { text: `${t("Speakers")}: ${state.speakers.map((s) => s.name || s.label).join(", ")}` }));
    } else if (state.speakers_error) {
      buttons.push(el("p.muted", { text: `${t("Speakers not recognised")}: ${state.speakers_error}` }));
    }
    extra.replaceChildren(...buttons);
    actionsList.replaceChildren(...(state.actions || []).length ? [
      el("h3", { text: t("Action items") }),
      ...state.actions.map((action, number) => el("div.record-action", {}, [
        el("span", { text: action.text }),
        action.done
          ? el("span.muted", { text: action.done === "event" ? t("Added to the calendar") : t("Reminder created") })
          : el("span.record-action-buttons", {}, [
            el("button.button.small", { text: t("Reminder"), onclick: () => scheduleAction(number, action, "reminder") }),
            el("button.button.small", { text: t("Calendar event"), onclick: () => scheduleAction(number, action, "event") }),
          ]),
      ])),
    ] : []);
  }

  /** Confirmation of an action item: title and time, then the reminder or the event is created. */
  function scheduleAction(number, action, kind) {
    const dialog = openDialog({ title: kind === "event" ? t("Add to the calendar") : t("Create a reminder") });
    const title = el("input", { value: action.text.slice(0, 120) });
    const when = el("input", { type: "datetime-local", value: inAnHour() });
    dialog.body.append(el("label.form-field", {}, [t("Title"), title]), el("label.form-field", {}, [t("When"), when]));
    const confirm = el("button.button.primary", { text: t("Create"), onclick: async () => {
      confirm.disabled = true;
      try {
        await client.request(`/api/record/${recording.id}/actions/${number}`, {
          method: "POST", body: { kind, title: title.value, at: when.value },
        });
        dialog.close();
        showToast(kind === "event" ? t("Added to the calendar") : t("Reminder created"));
        poll();
      } catch (error) {
        confirm.disabled = false;
        showToast(error.message, { error: true });
      }
    } });
    dialog.footer.append(el("button.button", { text: t("Cancel"), onclick: () => dialog.close() }), confirm);
  }

  async function downloadTranscript() {
    try {
      const response = await client.request(`/api/record/${recording.id}/transcript`);
      downloadBlob(await response.blob(), `transcript-${recording.id.slice(0, 8)}.md`);
    } catch (error) {
      showToast(error.message, { error: true });
    }
  }

  async function deleteRecording() {
    const sure = await confirmDialog(t("Delete the recording"),
      t("The audio and the transcript of this recording are deleted. The notes document stays in the chat."), t("Delete"), true);
    if (!sure) return;
    try {
      await client.request(`/api/record/${recording.id}`, { method: "DELETE" });
      showToast(t("Recording deleted"));
      close();
    } catch (error) {
      showToast(error.message, { error: true });
    }
  }
}

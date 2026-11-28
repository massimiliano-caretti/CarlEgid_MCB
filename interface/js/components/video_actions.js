/**
 * Actions on the videos of the chat (buttons over a video attachment):
 *
 *  - Extend     continues the video from its last frame; one prompt per extension
 *               (several extensions are chained), optional soundtrack for the result
 *  - Add audio  soundtrack for the video: music, ambience or a narration over music
 *
 * The engine runs the work as a background job (POST /api/videos/extend | /audio): the dialog
 * shows its progress and, when it is done, the new videos are added to the conversation
 * (the original is kept). Closing the dialog does not stop the job.
 */

import { mark, t, tEngine } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { openDialog } from "./dialog.js";
import { showToast } from "./toast.js";
import { fieldError } from "../utils/field_error.js";

const MAX_EXTENSIONS = 5;
const POLL_INTERVAL_MS = 2500;

const AUDIO_OPTIONS = [          // mark(): collected for the catalogs, translated with t() where shown
  ["none", mark("No audio")],
  ["music", mark("Music")],
  ["ambience", mark("Ambience")],
  ["narration", mark("Narration over music")],
];

/**
 * @param {object} file          video file of the chat ({ id, name, url })
 * @param {EngineClient} client
 * @param {"extend"|"audio"} mode
 * @param {Function} onDone      called when the new videos have been added to the chat
 */
export function openVideoActionDialog(file, client, mode, onDone) {
  const extend = mode === "extend";
  const { close, body, footer } = openDialog({ title: extend ? t("Extend the video") : t("Add audio to the video") });
  const prompts = el("div.video-extend-prompts");
  const addPrompt = el("button.button.small", { text: t("Add another extension") });
  const audio = el("select", {}, AUDIO_OPTIONS
    .filter(([value]) => extend || value !== "none")
    .map(([value, label]) => el("option", { value, text: t(label) })));
  const style = el("input", { placeholder: t("Mood or genre (optional), e.g. \"calm piano, melancholic\"") });
  const narration = el("textarea.video-narration", { rows: "3", placeholder: t("Text read aloud over the music") });
  const narrationField = el("label.form-field", {}, [t("Narration"), narration]);
  const progress = el("p.video-job-progress.muted");
  const start = el("button.button.primary", { text: extend ? t("Extend") : t("Add audio") });

  const promptInputs = () => [...prompts.querySelectorAll("textarea")];
  const appendPrompt = () => {
    const index = promptInputs().length + 1;
    const input = el("textarea.video-extend-prompt", {
      rows: "2", placeholder: t("What happens next? e.g. \"the camera pulls back and reveals the city at night\""),
    });
    prompts.append(el("label.form-field", {}, [t("Extension {index}", { index }), input]));
    addPrompt.disabled = index >= MAX_EXTENSIONS;
    input.focus();
  };
  addPrompt.addEventListener("click", appendPrompt);
  const updateNarration = () => { narrationField.hidden = audio.value !== "narration"; };
  audio.addEventListener("change", updateNarration);

  if (extend) {
    body.append(
      el("p.muted", { text: t("CarlEgid animates the last frame of the video with your description and joins the clips. Each extension adds about 2 seconds; the original video is kept.") }),
      prompts, addPrompt,
    );
    appendPrompt();
  } else {
    body.append(el("p.muted", { text: t("A soundtrack fitted to the length of the video. The silent version is kept.") }));
  }
  body.append(
    el("div.form-row", {}, [el("label.form-field", {}, [t("Audio"), audio]), el("label.form-field", {}, [t("Style"), style])]),
    narrationField, progress,
  );
  updateNarration();

  start.addEventListener("click", async () => {
    const texts = promptInputs().map((input) => input.value.trim()).filter(Boolean);
    if (extend && !texts.length) { showToast(t("Describe what should happen next"), { error: true }); return; }
    if (audio.value === "narration" && !narration.value.trim()) {
      fieldError(narration, t("Write the text of the narration"));
      return;
    }
    const options = { audio: audio.value, narration_text: narration.value.trim(), audio_style: style.value.trim() };
    start.disabled = true;
    try {
      const job = extend ? await client.extendVideo(file.id, texts, options) : await client.addAudioToVideo(file.id, options);
      progress.textContent = t("Working... you can close this window: the result will appear in the chat.");
      followJob(client, job.id, (text) => { progress.textContent = text; }, () => { close(); onDone(); });
    } catch (error) {
      showToast(error.message, { error: true });
      start.disabled = false;
    }
  });
  footer.append(el("button.button", { text: t("Close"), onclick: close }), start);
}

/** Polls the job until it ends; the progress lines come translated from the engine templates. */
export function followJob(client, jobId, onProgress, onDone) {
  const poll = async () => {
    let job;
    try {
      job = await client.videoJob(jobId);
    } catch (error) {
      showToast(error.message, { error: true });
      return;
    }
    if (job.state === "running") {
      onProgress(tEngine(job.status, job.status_key, job.status_params));
      setTimeout(poll, POLL_INTERVAL_MS);
    } else if (job.state === "done") {
      showToast(t("The new video was added to the chat"));
      onDone();
    } else {
      showToast(t("Video processing failed: {error}", { error: job.error || "" }), { error: true });
      onProgress("");
    }
  };
  setTimeout(poll, POLL_INTERVAL_MS);
}

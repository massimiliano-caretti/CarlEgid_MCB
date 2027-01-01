/**
 * Audio attachments of a turn: the player and (A63-11, audio.native_input) the path the recording took to the model,
 * "native audio" (heard directly) or "transcript", with its decoded length; the MIDI file test.
 */

import { el } from "../utils/dom.js";
import { t } from "../i18n/index.js";

const MIDI_EXTENSIONS = new Set(["mid", "midi", "kar", "rmi"]);

export function isMidiFileName(name) {
  return MIDI_EXTENSIONS.has(String(name || "").split(".").pop().toLowerCase());
}

/** The player, then the path used when the engine recorded one (nothing more with the switch off). */
export function renderAudioAttachment(file, url) {
  const player = el("audio", { src: url, controls: true, preload: "metadata" });
  if (!file.input_path) return el("div.attachment-audio", {}, [player]);
  const heard = file.input_path === "native audio";
  const length = file.duration_s ? ` · ${Number(file.duration_s).toFixed(1)} s` : "";
  const path = el("span.attachment-audio-path", {
    text: (heard ? t("Heard directly by the model") : t("Via transcription")) + length, title: file.input_reason || "" });
  return el("div.attachment-audio", {}, [player, path]);
}

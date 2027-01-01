/**
 * Voice input of the chat: which program records the microphone on this computer (the webview of VS Code cannot
 * reach the microphone itself). Only programs already installed are used, never installed by CarlEgid:
 *   Linux    arecord (alsa-utils), else ffmpeg (PulseAudio / PipeWire), else sox `rec`
 *   macOS    ffmpeg (AVFoundation, default input), else sox `rec`
 *   Windows  sox `rec`, else `sox -d` (the Windows build has no `rec`; ffmpeg needs the name of the device there)
 * The recording is a 16 kHz mono WAV file, what the engine's transcription (POST /api/speech/transcribe) reads.
 *
 * Pure module (no VS Code): `which` is injected, tested with `node --test`.
 */

"use strict";

const SAMPLE_RATE = "16000";

/** {program, args} recording into `file` until the process is interrupted, or null when nothing can record. */
function recorderCommand(platform, which, file) {
  const has = (name) => Boolean(which(name));
  if (platform === "linux" && has("arecord")) {
    return { program: "arecord", args: ["-q", "-f", "S16_LE", "-r", SAMPLE_RATE, "-c", "1", "-t", "wav", file] };
  }
  if (platform === "linux" && has("ffmpeg")) {
    return { program: "ffmpeg", args: ["-loglevel", "error", "-f", "pulse", "-i", "default", "-ac", "1", "-ar", SAMPLE_RATE, "-y", file] };
  }
  if (platform === "darwin" && has("ffmpeg")) {
    return { program: "ffmpeg", args: ["-loglevel", "error", "-f", "avfoundation", "-i", ":0", "-ac", "1", "-ar", SAMPLE_RATE, "-y", file] };
  }
  if (has("rec")) {
    return { program: "rec", args: ["-q", "-c", "1", "-r", SAMPLE_RATE, file] };
  }
  // The Windows build of sox ships sox.exe only (no "rec"): "-d" is the default input device, as for rec
  if (has("sox")) {
    return { program: "sox", args: ["-q", "-d", "-c", "1", "-r", SAMPLE_RATE, file] };
  }
  return null;
}

/** What to install for voice input on this system (shown to the user, never run). */
function installHint(platform) {
  if (platform === "linux") return "alsa-utils (arecord), ffmpeg or sox";
  if (platform === "darwin") return "ffmpeg or sox (e.g. brew install ffmpeg)";
  return "sox";
}

module.exports = { recorderCommand, installHint, SAMPLE_RATE };

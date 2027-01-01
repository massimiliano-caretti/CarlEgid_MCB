/**
 * Audio and MIDI attachments of the chat: VS Code's text editor cannot show them ("the file is binary"), so the
 * extension plays them in a small player beside the chat. A MIDI file is played through the WAV rendering CarlEgid
 * writes next to it (create_midi / create_score: <name>.wav); without one it is opened with the computer's own program.
 * Pure helpers (no vscode API): tested in test/media_files.test.js.
 */

"use strict";

const path = require("path");

const AUDIO_SUFFIXES = new Set([".wav", ".mp3", ".ogg", ".oga", ".opus", ".flac", ".m4a", ".aac", ".aif", ".aiff", ".weba"]);
const MIDI_SUFFIXES = new Set([".mid", ".midi", ".kar", ".rmi", ".smf"]);
const AUDIO_TYPES = {
  ".wav": "audio/wav", ".mp3": "audio/mpeg", ".ogg": "audio/ogg", ".oga": "audio/ogg", ".opus": "audio/ogg",
  ".flac": "audio/flac", ".m4a": "audio/mp4", ".aac": "audio/aac", ".aif": "audio/aiff", ".aiff": "audio/aiff",
  ".weba": "audio/webm",
};

/** "audio", "midi" or "" for any other file. */
function mediaKind(file) {
  const suffix = path.extname(String(file || "")).toLowerCase();
  if (AUDIO_SUFFIXES.has(suffix)) return "audio";
  if (MIDI_SUFFIXES.has(suffix)) return "midi";
  return "";
}

/**
 * The file to play for an attachment: the file itself for audio; for MIDI the WAV rendering next to it
 * (same name, .wav), or null when there is none. `exists(path)` is injected (fs.existsSync in the extension).
 */
function playableFile(file, exists) {
  const kind = mediaKind(file);
  if (kind === "audio") return file;
  if (kind !== "midi") return null;
  const parsed = path.parse(file);
  const candidate = path.join(parsed.dir, `${parsed.name}.wav`);
  return exists(candidate) ? candidate : null;
}

function escapeHtml(text) {
  return String(text).replace(/[&<>"']/g, (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[char]);
}

/** The player page: one <audio> element, no script; `source` is a webview URI, `cspSource` the webview's own origin. */
function playerHtml({ source, title, note, cspSource, mime }) {
  const csp = `default-src 'none'; media-src ${cspSource}; style-src 'unsafe-inline'`;
  return `<!DOCTYPE html>
<html><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="${escapeHtml(csp)}">
<style>
  body { font-family: var(--vscode-font-family); color: var(--vscode-foreground); padding: 16px; }
  h1 { font-size: 1.1em; font-weight: 600; margin: 0 0 12px; word-break: break-all; }
  audio { width: 100%; }
  p { color: var(--vscode-descriptionForeground); font-size: 0.9em; }
</style></head>
<body>
  <h1>${escapeHtml(title)}</h1>
  <audio controls autoplay><source src="${escapeHtml(source)}" type="${escapeHtml(mime || "audio/wav")}"></audio>
  ${note ? `<p>${escapeHtml(note)}</p>` : ""}
</body></html>`;
}

function audioType(file) {
  return AUDIO_TYPES[path.extname(String(file || "")).toLowerCase()] || "audio/wav";
}

/**
 * The file a name in the answer points at (`song.wav`, `outputs/song.wav`): an absolute path as it is; a relative one
 * under the workspace folder when it is there, else in the folders of the files the chat produced (the chat's own
 * folder, where CarlEgid writes its outputs). "" when none has it. `exists(path)` is injected.
 */
function resolveChatFile(target, root, folders, exists) {
  const text = String(target || "").trim();
  if (!text) return "";
  if (path.isAbsolute(text)) return exists(text) ? path.resolve(text) : "";
  const bases = [root, ...(folders || [])].filter(Boolean);
  for (const base of bases) {
    const candidate = path.resolve(base, text);
    if (exists(candidate)) return candidate;
  }
  // `outputs/song.wav` named from inside the chat folder, with the produced file in <chat>/outputs
  for (const base of folders || []) {
    const candidate = path.resolve(base, path.basename(text));
    if (base && exists(candidate)) return candidate;
  }
  return "";
}

module.exports = { mediaKind, playableFile, playerHtml, audioType, resolveChatFile };

/**
 * Microphone button of the chat: records with a program of this computer (lib/recorder.js), then sends the audio
 * to CarlEgid's transcription (POST /api/speech/transcribe, the same speech-to-text as the web interface) and puts
 * the text in the input box. Recording starts and stops only on the user's clicks; it stops by itself after
 * MAX_SECONDS. The audio file is deleted as soon as it has been sent.
 */

"use strict";

const fs = require("fs");
const os = require("os");
const path = require("path");
const { spawn } = require("child_process");
const { recorderCommand, installHint } = require("../lib/recorder");
const { engineLanguage } = require("../lib/l10n");

const MAX_SECONDS = 120;

function which(program) {
  const dirs = String(process.env.PATH || "").split(path.delimiter).filter(Boolean);
  const names = process.platform === "win32" ? [`${program}.exe`, `${program}.cmd`] : [program];
  for (const dir of dirs) {
    for (const name of names) {
      const candidate = path.join(dir, name);
      try {
        fs.accessSync(candidate, fs.constants.X_OK);
        return candidate;
      } catch (_) { /* not here */ }
    }
  }
  return null;
}

class VoiceInput {
  constructor(app, language) {
    this.app = app;
    this.language = engineLanguage(language || "en");
    this.process = null;
    this.file = null;
    this.timer = null;
    this.stopped = null;
  }

  get recording() {
    return Boolean(this.process);
  }

  /** Starts recording; throws an Error with the text for the user when nothing can record here. */
  start() {
    if (this.process) return;
    const file = path.join(os.tmpdir(), `carlegid-voice-${process.pid}-${Date.now()}.wav`);
    const command = recorderCommand(process.platform, which, file);
    if (!command) {
      throw new Error(this.app.t("No program to record the microphone was found: install {programs}", { programs: installHint(process.platform) }));
    }
    const child = spawn(command.program, command.args, { stdio: ["ignore", "ignore", "pipe"] });
    let errors = "";
    child.stderr.on("data", (chunk) => { errors += String(chunk).slice(0, 2000); });
    this.stopped = new Promise((resolve) => child.on("close", (code) => resolve({ code, errors })));
    child.on("error", () => {});
    this.process = child;
    this.file = file;
    this.timer = setTimeout(() => this.process === child && child.kill("SIGINT"), MAX_SECONDS * 1000);
  }

  /** Stops the recording and returns the transcribed text ("" when nothing was said). */
  async stop() {
    const child = this.process;
    if (!child) return "";
    clearTimeout(this.timer);
    this.process = null;
    child.kill("SIGINT");
    const { errors } = await Promise.race([this.stopped, new Promise((resolve) => setTimeout(() => {
      child.kill("SIGKILL");
      resolve({ code: null, errors: "" });
    }, 4000))]);
    const file = this.file;
    this.file = null;
    try {
      const bytes = fs.existsSync(file) ? fs.readFileSync(file) : Buffer.alloc(0);
      if (bytes.length <= 44) throw new Error(this.app.t("Nothing was recorded: {detail}", { detail: errors.trim().split("\n").pop() || this.app.t("check the microphone") }));
      const result = await this.app.client.upload("/api/speech/transcribe", "audio", bytes, "voice.wav", { language: this.language });
      return String((result && result.text) || "").trim();
    } finally {
      fs.rm(file, { force: true }, () => {});
    }
  }

  dispose() {
    clearTimeout(this.timer);
    if (this.process) this.process.kill("SIGKILL");
    if (this.file) fs.rm(this.file, { force: true }, () => {});
    this.process = null;
  }
}

module.exports = { VoiceInput, MAX_SECONDS, which };

"use strict";

/** Voice input: the recorder chosen from what is installed (never installed by CarlEgid), and the multipart upload. */

const test = require("node:test");
const assert = require("node:assert/strict");
const { recorderCommand, installHint } = require("../lib/recorder");
const { EngineClient } = require("../lib/engine_client");

const only = (...names) => (name) => (names.includes(name) ? `/usr/bin/${name}` : null);

test("the recorder follows the platform and the programs that exist", () => {
  assert.equal(recorderCommand("linux", only("arecord", "ffmpeg"), "/tmp/a.wav").program, "arecord");
  const ffmpeg = recorderCommand("linux", only("ffmpeg"), "/tmp/a.wav");
  assert.equal(ffmpeg.program, "ffmpeg");
  assert.ok(ffmpeg.args.includes("pulse") && ffmpeg.args.at(-1) === "/tmp/a.wav" && ffmpeg.args.includes("16000"));
  assert.ok(recorderCommand("darwin", only("ffmpeg"), "/tmp/a.wav").args.includes("avfoundation"));
  assert.equal(recorderCommand("win32", only("rec"), "C:/a.wav").program, "rec");
  assert.equal(recorderCommand("win32", only("ffmpeg"), "C:/a.wav"), null);
  assert.equal(recorderCommand("linux", only(), "/tmp/a.wav"), null);
  assert.ok(installHint("linux").includes("arecord"));
});

test("a recording is posted as multipart form data with its language", async () => {
  let seen = null;
  const client = new EngineClient({
    baseUrl: () => "http://127.0.0.1:8780",
    fetchImpl: async (url, options) => {
      seen = { url, options };
      return { ok: true, status: 200, json: async () => ({ text: "ciao" }) };
    },
  });
  const result = await client.upload("/api/speech/transcribe", "audio", Buffer.from("RIFF"), "voice.wav", { language: "it" });
  assert.deepEqual(result, { text: "ciao" });
  assert.equal(seen.url, "http://127.0.0.1:8780/api/speech/transcribe");
  assert.ok(seen.options.body instanceof FormData);
  assert.equal(seen.options.body.get("language"), "it");
  assert.equal(seen.options.headers, undefined);                // the boundary header is set by fetch
  const failing = new EngineClient({ baseUrl: () => "http://x", fetchImpl: async () => ({ ok: false, status: 400, statusText: "", json: async () => ({ detail: "Empty audio" }) }) });
  await assert.rejects(failing.upload("/api/speech/transcribe", "audio", Buffer.alloc(0), "v.wav"), /Empty audio/);
});

"use strict";
const test = require("node:test");
const assert = require("node:assert");
const path = require("path");
const { mediaKind, playableFile, playerHtml, audioType } = require("../lib/media_files");

test("audio and MIDI attachments are recognised; other files are not", () => {
  assert.strictEqual(mediaKind("/x/song.WAV"), "audio");
  assert.strictEqual(mediaKind("/x/song.mp3"), "audio");
  assert.strictEqual(mediaKind("/x/tune.mid"), "midi");
  assert.strictEqual(mediaKind("/x/karaoke.kar"), "midi");
  assert.strictEqual(mediaKind("/x/notes.txt"), "");
  assert.strictEqual(mediaKind("/x/picture.png"), "");
});

test("a MIDI file plays through the WAV next to it, an audio file plays itself", () => {
  const folder = path.join("/tmp", "outputs");
  const wav = path.join(folder, "ode.wav");
  assert.strictEqual(playableFile(path.join(folder, "ode.mid"), (p) => p === wav), wav);
  assert.strictEqual(playableFile(path.join(folder, "ode.mid"), () => false), null);
  assert.strictEqual(playableFile(wav, () => false), wav);
  assert.strictEqual(playableFile(path.join(folder, "a.txt"), () => true), null);
});

test("the player page has no script and escapes the names", () => {
  const html = playerHtml({ source: "vscode-resource://x/ode.wav", title: '<img src=x onerror="a()">.mid',
                            note: "MIDI & WAV", cspSource: "vscode-webview://abc", mime: audioType("ode.wav") });
  assert.ok(!/<script/i.test(html));
  assert.ok(html.includes("&lt;img src=x onerror=&quot;a()&quot;&gt;.mid"));
  assert.ok(html.includes("MIDI &amp; WAV"));
  assert.ok(html.includes("media-src vscode-webview://abc"));
  assert.ok(html.includes('type="audio/wav"'));
});

test("a file named only by its name in an answer is found in the chat's folder", () => {
  const { resolveChatFile } = require("../lib/media_files");
  const root = path.join("/tmp", "project");
  const chat = path.join("/tmp", "data", "workspace", "abc", "outputs");
  const wav = path.join(chat, "song.wav");
  const exists = (p) => p === wav;
  assert.strictEqual(resolveChatFile("song.wav", root, [chat], exists), wav);
  assert.strictEqual(resolveChatFile("outputs/song.wav", root, [chat], exists), wav);
  assert.strictEqual(resolveChatFile(wav, root, [], exists), wav);
  assert.strictEqual(resolveChatFile("missing.wav", root, [chat], exists), "");
  const local = path.join(root, "song.wav");
  assert.strictEqual(resolveChatFile("song.wav", root, [chat], (p) => p === local || p === wav), local);
});

"""
Her speaker and her microphone, two independent switches (the owner, 2026-11-16), in headless Chrome on the real
modules (VoiceOutput, VoiceInput, the companion's window, the chat's voice methods) with a fake microphone and an
engine stub (skipped without a browser):
  - both on: the voice conversation (she reads aloud and listens); both off: she neither speaks nor listens, her lips
    still move; speaker on + microphone off: she talks, you type; microphone on + speaker off: you speak, she answers
    on her lips only;
  - the microphone turned off stops a recording at once and throws it away (nothing transcribed or sent); the speaker
    turned off silences the voice at once and the rest of a streamed answer goes on her lips;
  - each choice is remembered, the one switch of before is migrated; out of the browser the switches work the same.
"""

from __future__ import annotations

import threading
from functools import partial
from http.server import ThreadingHTTPServer

from tests.interface.test_composer_plus import INTERFACE, _Quiet

import pytest

playwright = pytest.importorskip("playwright.sync_api")

ARGS = ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream", "--autoplay-policy=no-user-gesture-required"]

SETUP = r"""
async () => {
  for (const href of ["/css/tokens.css", "/css/layout.css", "/css/composer.css", "/css/companion.css"]) {
    document.head.append(Object.assign(document.createElement("link"), { rel: "stylesheet", href }));
  }
  document.body.innerHTML = '<main id="chat"></main><div id="toast-layer"></div>';
  localStorage.clear();
  const { appState, migrateCompanionSilent } = await import("/js/state/app_state.js");
  const { CompanionController } = await import("/js/components/companion_panel.js");
  const { VoiceOutput } = await import("/js/components/voice_output.js");
  const { VoiceInput } = await import("/js/components/voice_input.js");
  const { ChatVoiceMethods } = await import("/js/chat_voice.js");
  const log = { synth: 0, transcribed: 0, sent: [], plays: [] };
  const wav = (seconds) => {                         // a quiet tone, PCM 16-bit mono 8 kHz
    const n = Math.round(8000 * seconds), view = new DataView(new ArrayBuffer(44 + n * 2));
    const text = (at, s) => [...s].forEach((c, i) => view.setUint8(at + i, c.charCodeAt(0)));
    text(0, "RIFF"); view.setUint32(4, 36 + n * 2, true); text(8, "WAVEfmt "); view.setUint32(16, 16, true);
    view.setUint16(20, 1, true); view.setUint16(22, 1, true); view.setUint32(24, 8000, true);
    view.setUint32(28, 16000, true); view.setUint16(32, 2, true); view.setUint16(34, 16, true);
    text(36, "data"); view.setUint32(40, n * 2, true);
    for (let i = 0; i < n; i++) view.setInt16(44 + i * 2, Math.sin(i / 8) * 800, true);
    return new Blob([view.buffer], { type: "audio/wav" });
  };
  const client = {
    personas: async () => [{ id: "assistant", person: "MainProfile", person_full: "MainProfile Test", builtin: true,
                             label: "Assistant", avatar: { character: "orb" } }],
    request: async () => { throw new Error("no engine"); },
    synthesize: async () => { log.synth += 1; return wav(3); },
    transcribe: async () => { log.transcribed += 1; return { text: "ciao MainProfile" }; },
  };
  const voiceOutput = new VoiceOutput(client, () => null);
  const voiceInput = new VoiceInput(client);
  voiceOutput.events.addEventListener("play", (e) => log.plays.push(e.detail.silent ? "lips" : "voice"));
  const companion = new CompanionController({ client, voiceOutput, voiceInput });
  const chat = Object.assign(Object.create(ChatVoiceMethods.prototype), {
    voiceMode: false, voiceInput, voiceOutput, bargeIn: { start() {}, stop() {} }, setStatus() {},
    composer: { setMicState() {}, setVoiceModeState() {}, setVoiceNoteState() {}, setText() {}, textarea: { value: "" } },
    send: async ({ text }) => { log.sent.push(text); },
  });
  chat.watchCompanionVoice();
  appState.setPreference("companion", true);
  appState.set({ config: { features: ["voice"] } });
  const until = async (test, ms = 5000) => {
    const end = performance.now() + ms;
    while (!test()) {
      if (performance.now() > end) return false;
      await new Promise((r) => setTimeout(r, 20));
    }
    return true;
  };
  await until(() => companion.panel && !companion.panel.hidden);
  const state = () => {
    const p = appState.get("preferences");
    let stored = {};
    try { stored = JSON.parse(localStorage.getItem("carlegid.preferences") || "{}"); } catch (_) {}
    return {
      speaker: companion.speakerButton.classList.contains("on"), mic: companion.micButton.classList.contains("on"),
      speakerPressed: companion.speakerButton.getAttribute("aria-pressed"), speakerTitle: companion.speakerButton.title,
      micLabel: companion.micButton.getAttribute("aria-label"), voiceMode: chat.voiceMode,
      mute: voiceOutput.silent, aloud: voiceOutput.aloud, deaf: voiceInput.silent, recording: voiceInput.recording,
      micOff: appState.get("companionMicOff"), silentCompanion: appState.get("silentCompanion"),
      prefs: [p.companionSpeaker, p.companionMic], stored: Object.keys(stored).length ? [stored.companionSpeaker, stored.companionMic] : null,
      chips: companion.panel.querySelectorAll(".companion-window .companion-voice").length,
    };
  };
  window.t = { appState, migrateCompanionSilent, companion, chat, voiceOutput, voiceInput, log, until, state };
  return Boolean(await until(() => voiceInput.recording));
}
"""

SCENARIO = r"""
async () => {
  const { companion, chat, voiceOutput, voiceInput, log, until, state } = window.t;
  const out = {};
  out.both = state();                                         // both on: the voice conversation, listening
  // microphone off while it records: stops at once, nothing transcribed or sent
  companion.micButton.click();
  out.micStopsAtOnce = await until(() => !voiceInput.recording, 300);
  await new Promise((r) => setTimeout(r, 400));
  out.afterMicOff = { ...state(), transcribed: log.transcribed, sent: log.sent.length };
  // speaker on + mic off: she talks (her voice), you type; dictation refused
  log.plays.length = 0;
  const reading = voiceOutput.speak("Ciao, come stai oggi? Io sto bene, grazie.");
  out.voicePlaying = await until(() => voiceOutput.audio && !voiceOutput.audio.paused && voiceOutput.audio.currentTime > 0);
  const audio = voiceOutput.audio;
  await chat.toggleMicrophone();
  out.dictation = { recording: voiceInput.recording, toast: document.getElementById("toast-layer").textContent };
  // speaker off while she speaks: the voice stops at once
  companion.speakerButton.click();
  out.audioStopped = audio.paused && voiceOutput.audio === null;
  await reading;
  out.bothOff = { ...state(), plays: [...log.plays] };        // both off: grey, lips only
  log.plays.length = 0;
  const synth = log.synth;
  await voiceOutput.speak("Va bene.");
  out.bothOffSpeak = { plays: [...log.plays], synth: log.synth - synth };
  // mic on + speaker off: she listens, answers on her lips
  companion.micButton.click();
  out.micOnly = { ...state(), listening: await until(() => voiceInput.recording) };
  log.plays.length = 0;
  const synth2 = log.synth;
  await voiceOutput.speak("Ti ascolto.");
  out.micOnlySpeak = { plays: [...log.plays], synth: log.synth - synth2 };
  // both on again; a streamed answer: the speaker off mid-sentence sends the rest to her lips
  companion.speakerButton.click();
  out.bothAgain = state();
  log.plays.length = 0;
  voiceOutput.beginStream();
  voiceOutput.pushText("Questa è la prima frase della risposta. ");
  voiceOutput.pushText("E questa è la seconda frase, un po' più lunga. ");
  voiceOutput.flushStream();
  await until(() => voiceOutput.audio && !voiceOutput.audio.paused && voiceOutput.audio.currentTime > 0);
  companion.speakerButton.click();
  await voiceOutput.endStream();
  out.streamed = [...log.plays];
  return out;
}
"""

POPPED = r"""
async () => {
  const { companion, voiceInput, until, state } = window.t;
  const out = { out: companion.panel.ownerDocument !== document };
  out.before = state();
  companion.micButton.click();                                 // her button in her own window
  out.micOff = { ...state(), stopped: await until(() => !voiceInput.recording, 300) };
  companion.speakerButton.click();
  out.bothOff = state();
  companion.speakerButton.click();
  companion.micButton.click();
  out.bothOn = { ...state(), listening: await until(() => voiceInput.recording) };
  return out;
}
"""


def _browser(p):
    for options in ({}, {"channel": "chrome"}):
        try:
            return p.chromium.launch(args=ARGS, **options)
        except Exception as exc:                              # no browser build installed
            reason = exc
    pytest.skip(f"headless Chromium not available: {reason}")


def _run(script, popout=False):
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Quiet, directory=str(INTERFACE)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with playwright.sync_playwright() as p:
            browser = _browser(p)
            context = browser.new_context(permissions=["microphone"], viewport={"width": 1200, "height": 800})
            page = context.new_page()
            page.goto(f"http://127.0.0.1:{server.server_address[1]}/js/state/app_state.js", wait_until="domcontentloaded")
            if not page.evaluate(SETUP):
                browser.close()
                pytest.skip("the fake microphone did not start in this browser")
            if popout:
                if not page.evaluate("Boolean(window.documentPictureInPicture)"):
                    browser.close()
                    pytest.skip("this Chrome has no Document Picture-in-Picture")
                page.click(".companion-popout")
                page.wait_for_function("window.t.companion.popout.open")
            result = page.evaluate(script)
            browser.close()
    finally:
        server.shutdown()
    return result


def test_her_speaker_and_microphone_are_independent_in_all_four_combinations():
    out = _run(SCENARIO)
    both = out["both"]
    assert both["chips"] == 2 and both["speaker"] and both["mic"] and both["voiceMode"] and both["recording"]
    assert not both["mute"] and both["aloud"] and not both["deaf"] and both["micOff"] is False
    assert both["speakerPressed"] == "true" and both["speakerTitle"].startswith("The avatar's speaker is on")
    # microphone off: stopped at once, the recording thrown away; the speaker stays on
    assert out["micStopsAtOnce"]
    off = out["afterMicOff"]
    assert off["speaker"] and not off["mic"] and not off["voiceMode"] and off["deaf"] and off["micOff"]
    assert off["transcribed"] == 0 and off["sent"] == 0 and off["prefs"] == [True, False] and off["stored"] == [True, False]
    assert off["micLabel"].startswith("The avatar's microphone is off") and off["silentCompanion"] is False
    # speaker on + mic off: her voice, no dictation
    assert out["voicePlaying"] and not out["dictation"]["recording"] and "microphone is off" in out["dictation"]["toast"]
    # speaker off while she speaks: the voice stops at once; both off = grey, lips only
    assert out["audioStopped"]
    grey = out["bothOff"]
    assert not grey["speaker"] and not grey["mic"] and grey["mute"] and grey["deaf"] and grey["silentCompanion"] is True
    assert grey["plays"][0] == "voice" and grey["stored"] == [False, False]
    assert out["bothOffSpeak"] == {"plays": ["lips"], "synth": 0}
    # mic on + speaker off: she listens, her answer on her lips only
    only = out["micOnly"]
    assert only["mic"] and not only["speaker"] and only["voiceMode"] and only["listening"] and only["mute"]
    assert not only["deaf"] and only["silentCompanion"] is False and only["micOff"] is False
    assert out["micOnlySpeak"] == {"plays": ["lips"], "synth": 0}
    again = out["bothAgain"]
    assert again["speaker"] and again["mic"] and again["aloud"] and again["stored"] == [True, True]
    # the streamed answer: her voice on the first sentence, the rest on her lips after the speaker went off
    assert out["streamed"] == ["voice", "lips"]


def test_her_switches_work_out_of_the_browser():
    out = _run(POPPED, popout=True)
    assert out["out"] and out["before"]["speaker"] and out["before"]["mic"]
    assert out["micOff"]["stopped"] and not out["micOff"]["mic"] and out["micOff"]["speaker"]
    assert out["bothOff"]["silentCompanion"] is True and not out["bothOff"]["speaker"]
    assert out["bothOn"]["speaker"] and out["bothOn"]["mic"] and out["bothOn"]["listening"]


MIGRATE = r"""
() => {
  const { migrateCompanionSilent } = window.t;
  return [migrateCompanionSilent({ companionSilent: true }), migrateCompanionSilent({ companionSilent: false }),
          migrateCompanionSilent({ companionSilent: true, companionMic: true }), migrateCompanionSilent({ theme: "dark" })];
}
"""


def test_the_one_switch_of_before_becomes_both():
    silent, voiced, mixed, untouched = _run(MIGRATE)
    assert silent == {"companionSpeaker": False, "companionMic": False}
    assert voiced == {"companionSpeaker": True, "companionMic": True}
    assert mixed == {"companionSpeaker": False, "companionMic": True}
    assert untouched == {"theme": "dark"}

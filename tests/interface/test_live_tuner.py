"""
The live tuner (I181, the music row of docs/AGENT_REVIEW_2026-10-10.md; interface/js/audio/pitch_yin.js,
interface/js/components/live_tuner.js), behind music.live_tuner (off by default):

  - the pitch of synthetic tones from the low E of a bass (41.2 Hz) to A6 within 1.5 cents, at 48 and 44.1 kHz;
    silence and noise give no reading; the nearest note, its cents and the reference A4;
  - off: GET /api/config says live_tuner false and app_shell never imports the module; on: the More > Media entry,
    gone again when the switch goes off; the A4 of music.reference_a4;
  - the microphone only after Start; a 440 Hz input reads A4 in tune, 452 Hz reads A4 sharp; closing the dialog stops
    the tracks and closes the audio context; a refused microphone is said.
"""

from __future__ import annotations

from pathlib import Path

from tests.interface.test_artifacts_interface import needs_node, run_node

ROOT = Path(__file__).resolve().parents[2]


@needs_node
def test_pitch_of_synthetic_tones_notes_and_cents():
    out = run_node("""
const m = await import("__JS__/audio/pitch_yin.js");
const tone = (hz, rate, n = 4096) => Float32Array.from({ length: n }, (_, i) =>
  0.4 * Math.sin(2 * Math.PI * hz * i / rate) + 0.25 * Math.sin(4 * Math.PI * hz * i / rate) + 0.1 * Math.sin(6 * Math.PI * hz * i / rate));
const errors = [];
for (const rate of [48000, 44100]) for (const hz of [41.2, 55, 82.41, 110, 196, 329.63, 440, 987.77, 1318.5, 1760]) {
  const found = m.tunerPitch(tone(hz, rate), rate);
  errors.push(found ? Math.abs(1200 * Math.log2(found.hz / hz)) : 99);
}
let seed = 7; const noise = Float32Array.from({ length: 4096 }, () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647 - 0.5; });
console.log(JSON.stringify({ worst: Math.max(...errors), silence: m.tunerPitch(new Float32Array(4096), 48000),
  noise: m.tunerPitch(noise, 48000), a4: m.noteOf(440), sharp: m.noteOf(452).cents, low: m.noteOf(41.2),
  ref432: m.noteOf(432, 432).cents, badRef: m.noteOf(440, 12).cents, median: m.steady([440, 880, 441, 439, 0]),
  none: m.steady([NaN]) }));
""")
    assert out["worst"] < 1.5
    assert out["silence"] is None and out["noise"] is None
    assert out["a4"]["name"] == "A" and out["a4"]["octave"] == 4 and out["a4"]["cents"] == 0 and out["a4"]["solfege"] == "La"
    assert 45 < out["sharp"] < 47
    assert (out["low"]["name"], out["low"]["octave"]) == ("E", 1)
    assert out["ref432"] == 0 and out["badRef"] == 0
    assert out["median"] == 440.5 and out["none"] is None


TUNER_SETUP = r"""
document.head = new FakeNode("head");
document.head.append = function (...nodes) { FakeNode.prototype.append.call(this, ...nodes); nodes.forEach((n) => n.dispatch("load")); };
const media = new FakeNode("div"); byId["more-group-media-list"] = media;
const realGet = document.getElementById;
document.getElementById = (id) => realGet(id) || walk(media).find((n) => n.attrs.id === id || n.id === id) || null;
let frequency = 440;
const stopped = []; let closed = 0; const asked = [];
const stream = { getTracks: () => [{ stop: () => stopped.push(1) }] };
class FakeContext {
  constructor() { this.sampleRate = 48000; }
  createAnalyser() { return { fftSize: 0, getFloatTimeDomainData: (buffer) => {
    for (let i = 0; i < buffer.length; i += 1) buffer[i] = 0.4 * Math.sin(2 * Math.PI * frequency * i / 48000); } }; }
  createMediaStreamSource() { return { connect() {} }; }
  close() { closed += 1; }
}
const pending = [];
const schedule = (run) => { pending.push(run); return pending.length; };
const step = (times) => { for (let i = 0; i < times; i += 1) { const run = pending.shift(); if (run) run(); } };
const textOf = (node) => node.textContent;
"""


@needs_node
def test_entry_follows_the_switch_and_the_dialog_reads_the_microphone_only_after_start():
    out = run_node(TUNER_SETUP + """
const tuner = await import("__JS__/components/live_tuner.js");
const none = tuner.startLiveTuner({ live_tuner: false });
const entry = tuner.startLiveTuner({ live_tuner: { a4: 440 } });
const listed = media.children.length;
tuner.startLiveTuner({ live_tuner: { a4: 440 } });
const once = media.children.length;
tuner.startLiveTuner({ live_tuner: false });
const gone = media.children.length;
const page = await tuner.openTuner({ a4: 440, schedule, cancel() {}, AudioContext: FakeContext,
  getUserMedia: async (constraints) => { asked.push(constraints); return stream; } });
const beforeStart = asked.length;
await page.button.click();
step(6);
const inTune = { note: textOf(page.noteName), readout: textOf(page.readout), needle: page.needle.style.transform };
frequency = 452;
step(8);
const sharp = textOf(page.readout);
const button = textOf(page.button);
page.close();
console.log(JSON.stringify({ none, listed, once, gone, beforeStart, asked: asked.length,
  echo: asked[0].audio.echoCancellation, inTune, sharp, button, stopped: stopped.length, closed,
  states: [tuner.tuneState(4.9), tuner.tuneState(-6), tuner.tuneState(6)], angles: [tuner.needleAngle(-80), tuner.needleAngle(25)],
  refs: [tuner.referenceA4("442"), tuner.referenceA4("1000"), tuner.referenceA4(undefined, 415)] }));
""")
    assert out["none"] is None and out["listed"] == 1 and out["once"] == 1 and out["gone"] == 0
    assert out["beforeStart"] == 0 and out["asked"] == 1 and out["echo"] is False
    assert out["inTune"]["note"] == "A" and "440.0 Hz" in out["inTune"]["readout"] and "in tune" in out["inTune"]["readout"]
    assert abs(float(out["inTune"]["needle"][len("rotate("):-len("deg)")])) < 1       # 440 Hz: within a cent
    assert "sharp" in out["sharp"] and "+" in out["sharp"]
    assert out["button"] == "Stop" and out["stopped"] == 1 and out["closed"] == 1
    assert out["states"] == ["in-tune", "flat", "sharp"] and out["angles"] == [-60, 30]
    assert out["refs"] == [442, 440, 415]


@needs_node
def test_a_refused_microphone_is_said():
    out = run_node(TUNER_SETUP + """
const tuner = await import("__JS__/components/live_tuner.js");
const page = await tuner.openTuner({ schedule, cancel() {}, AudioContext: FakeContext,
  getUserMedia: async () => { throw new Error("Permission denied"); } });
await page.button.click();
console.log(JSON.stringify({ readout: textOf(page.readout), button: textOf(page.button) }));
""")
    assert out["readout"] == "Microphone not available: Permission denied" and out["button"] == "Start"


@needs_node
def test_the_microphone_is_released_when_closed_while_the_browser_asks():
    out = run_node(TUNER_SETUP + """
const tuner = await import("__JS__/components/live_tuner.js");
let grant = null;
const page = await tuner.openTuner({ schedule, cancel() {}, AudioContext: FakeContext,
  getUserMedia: (constraints) => { asked.push(constraints); return new Promise((done) => { grant = done; }); } });
const first = page.start();
await page.start();                                  // a second click while the browser asks: no second microphone
const requests = asked.length;
page.close();
grant(stream);
await first;
const afterClose = stopped.length;
class Broken { constructor() { throw new Error("no audio"); } }
const broken = await tuner.openTuner({ schedule, cancel() {}, AudioContext: Broken, getUserMedia: async () => stream });
await broken.start();
console.log(JSON.stringify({ requests, afterClose, pending: pending.length, afterError: stopped.length }));
""")
    assert out == {"requests": 1, "afterClose": 1, "pending": 0, "afterError": 2}


def test_off_by_default_and_never_loaded_while_off():
    from engine.core.settings import MusicSettings

    assert MusicSettings().live_tuner is False
    shell = (ROOT / "interface/js/components/app_shell.js").read_text(encoding="utf-8")
    assert 'if (!config?.live_tuner) return;\n    module = import("./live_tuner.js");' in shell
    assert "live_tuner" not in (ROOT / "interface/index.html").read_text(encoding="utf-8")


def test_config_says_live_tuner_with_the_reference(isolated_settings):
    from tests.unit.api.test_web_contracts_owner_devices import _client, _ok

    with _client() as owner:
        assert _ok(owner.get("/api/config"))["live_tuner"] is False
        music = owner.app.state.services.settings.music
        music.live_tuner, music.reference_a4 = True, 442.0
        assert _ok(owner.get("/api/config"))["live_tuner"] == {"a4": 442.0}

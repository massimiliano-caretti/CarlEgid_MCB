"""
The owner's samples through the interface's speech bridge (components/artifact_speech_bridge.js): speech.samples asks
the engine's listing, speech.sample fetches one WAV with the viewer's session and gives the page a File, an id that is
not "voice:<name>" / "recording:<time>" never reaches the engine; speech.record keeps the recording in his folder
(POST .../speech/samples) and still gives it back when that fails.
"""

from __future__ import annotations

from tests.interface.test_slash_menu import FAKE_DOM, needs_node, run_node

SCRIPT = FAKE_DOM + """
globalThis.FormData = class { constructor() { this.data = {}; } append(key, value, name) { this.data[key] = { value, name }; } };
const fetched = [];
globalThis.fetch = async (url, options) => { fetched.push({ url, auth: options.headers.Authorization });
  return { ok: true, blob: async () => new Blob(["RIFFxxxxWAVE"], { type: "audio/wav" }),
           headers: { get: () => 'attachment; filename="main_profile.wav"' } }; };
const { speechCall } = await import("__JS__/components/artifact_speech_bridge.js");
const sent = [];
const bridge = { artifactId: "a1", client: { authHeaders: () => ({ Authorization: "Bearer t" }) },
  call: async (url, options) => { sent.push({ url, method: options && options.method }); return { samples: [], total: 0 }; } };
const listed = await speechCall(bridge, "speech.samples", {});
const file = await speechCall(bridge, "speech.sample", { id: "voice:main_profile" });
let refused = null;
try { await speechCall(bridge, "speech.sample", { id: "voice:../other/secret" }); } catch (error) { refused = error.status; }
console.log(JSON.stringify({ listed, sent, fetched, name: file.name, type: file.type, isFile: file instanceof File,
  size: file.size, refused }));
"""


@needs_node
def test_samples_and_one_sample_go_to_the_owners_routes():
    out = run_node(SCRIPT)
    assert out["listed"] == {"samples": [], "total": 0}
    assert out["sent"] == [{"url": "/api/artifacts/a1/runtime/speech/samples"}]          # a GET
    assert out["fetched"] == [{"url": "/api/artifacts/a1/runtime/speech/samples/voice%3Apmain", "auth": "Bearer t"}]
    assert out["isFile"] and out["name"] == "main_profile.wav" and out["type"] == "audio/wav" and out["size"] == 12
    assert out["refused"] == 404 and len(out["fetched"]) == 1


KEEP = FAKE_DOM + """
globalThis.FormData = class { constructor() { this.data = {}; } append(key, value, name) { this.data[key] = { name, type: value.type }; } };
console.warn = () => {};
const { keepRecording } = await import("__JS__/components/artifact_speech_bridge.js");
const sent = [];
const ok = { call: async (url, options) => { sent.push({ url, method: options.method, file: options.body.data.file }); return {}; } };
await keepRecording(ok, "/api/artifacts/a1/runtime", new Blob(["x"], { type: "audio/webm;codecs=opus" }));
const failing = { call: async () => { throw new Error("offline"); } };
let survived = true;
try { await keepRecording(failing, "/api/artifacts/a1/runtime", new Blob(["x"], { type: "audio/ogg" })); }
catch (error) { survived = false; }
console.log(JSON.stringify({ sent, survived }));
"""


@needs_node
def test_a_recording_is_kept_and_a_failure_never_loses_it():
    out = run_node(KEEP)
    assert out["sent"] == [{"url": "/api/artifacts/a1/runtime/speech/samples", "method": "POST",
                            "file": {"name": "sample.webm", "type": "audio/webm;codecs=opus"}}]
    assert out["survived"] is True


def test_speech_record_keeps_what_it_recorded():
    from pathlib import Path

    source = (Path(__file__).resolve().parents[2] / "interface" / "js" / "components" /
              "artifact_speech_bridge.js").read_text(encoding="utf-8")
    record = source.split('case "speech.record": {', 1)[1].split("\n    }", 1)[0]
    assert "await keepRecording(bridge, base, recorded)" in record and "return recorded" in record

"""
The voice engine of a saved voice through the interface's speech bridge (components/artifact_speech_bridge.js):
speak / preview / clone carry "chatterbox" or "whisperspeech", anything else is sent as null (the voice's own).
"""

from __future__ import annotations

from tests.interface.test_slash_menu import FAKE_DOM, needs_node, run_node

SCRIPT = FAKE_DOM + """
globalThis.FormData = class { constructor() { this.data = {}; } append(key, value) { this.data[key] = value; } };
const { speechCall } = await import("__JS__/components/artifact_speech_bridge.js");
const sent = [];
const bridge = { artifactId: "a1", call: async (url, options) => { sent.push({ url, body: options && options.body }); return {}; } };
await speechCall(bridge, "speech.speak", { text: "Hi", voice: "cloned:me", engine: "whisperspeech" });
await speechCall(bridge, "speech.speak", { text: "Hi", voice: "cloned:me", engine: "<script>" });
await speechCall(bridge, "speech.preview", { voice: "cloned:me", engine: "chatterbox" });
await speechCall(bridge, "speech.clone", { name: "me", consent: true, sample: new Blob(["x"], { type: "audio/wav" }), engine: "whisperspeech" });
console.log(JSON.stringify({ speak: sent[0].body.engine, odd: sent[1].body.engine, preview: sent[2].body.engine,
  clone: sent[3].body.data.engine, consent: sent[3].body.data.consent }));
"""


@needs_node
def test_the_engine_goes_to_the_engine_only_when_known():
    out = run_node(SCRIPT)
    assert out == {"speak": "whisperspeech", "odd": None, "preview": "chatterbox", "clone": "whisperspeech",
                   "consent": "true"}

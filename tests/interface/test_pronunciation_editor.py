"""
UNS-24: the pronunciation dictionary editor (interface/js/components/pronunciation_editor.js, pronunciation_rows.js)
in node with the fake DOM and engine client of test_artifacts_interface.py:

  - nothing of the editor loads at start-up (the index's static module graph, the start-up catalog): Settings > Voice
    (voice_settings.js, itself loaded when Settings opens) imports it when its section first opens, next to "Try the
    voice" (the persona editor went with UI-26);
  - a user edits only their own entries (the shared ones are read-only, no pattern switch); adding, typing, "listen"
    (the usual /api/speech/synthesize with the unsaved entries), the sentence preview and Save send the exact bodies;
  - removing a word asks first; the owner gets the shared entries with the pattern switch.
"""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

from tests.interface.test_artifacts_interface import needs_node, run_node

ROOT = Path(__file__).resolve().parents[2]
SETUP = r"""
globalThis.Audio = class { constructor(url) { this.src = url; } addEventListener() {} play() { return Promise.resolve(); } pause() {} };
globalThis.URL.createObjectURL = () => "blob:x"; globalThis.URL.revokeObjectURL = () => {};
const SHARED = { word: "GPU", say: "gi pi u", ipa: "", language: "", whole_word: true, match_case: false, regex: false, on: true };
const { appState } = await import("__JS__/state/app_state.js");
const { renderPronunciationEditor } = await import("__JS__/components/pronunciation_editor.js");
const inputs = (root) => walk(root).filter((n) => n.tagName === "input" && n.attrs.type === "text");
const off = (node) => node.disabled === true || node.attrs.disabled !== undefined;
const radios = (root) => walk(root).filter((n) => n.tagName === "input" && n.attrs.type === "radio");
"""


def module_graph():
    spec = importlib.util.spec_from_file_location("serve_interface", ROOT / "interface" / "serve_interface.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    return server.module_graph(ROOT / "interface", "js/main.js")


def test_nothing_of_the_editor_loads_at_start_up():
    assert not [name for name in module_graph() if "pronunciation_" in name]
    assert not [name for name in module_graph() if "voice_settings" in name]
    voice = (ROOT / "interface" / "js" / "components" / "voice_settings.js").read_text(encoding="utf-8")
    assert re.search(r'import\("\./pronunciation_editor\.js"\)', voice) and 'from "./pronunciation' not in voice
    assert "Try the voice" in voice                                           # CarlEgid's own voice stays
    settings = (ROOT / "interface" / "js" / "components" / "settings_panel.js").read_text(encoding="utf-8")
    assert 'if (on("voice")) mountLater(body, "div.voice-settings", () => import("./voice_settings.js")' in settings
    start_up = json.loads((ROOT / "interface" / "i18n" / "it.json").read_text(encoding="utf-8"))
    page = json.loads((ROOT / "interface" / "i18n" / "pages" / "pronunciation" / "it.json").read_text(encoding="utf-8"))
    assert page and not set(page) & set(start_up) and "Pronunciation dictionary" in start_up


@needs_node
def test_a_user_edits_their_own_words_listens_and_saves():
    out = run_node(SETUP + """
appState.setPreference("voice", "paola");
const STATE = { everyone: [SHARED], mine: [], owner: false, limits: { everyone: 2000, mine: 500 } };
const client = fakeClient({
  "/api/speech/pronunciation/preview": { spoken: "La scheda" },
  "/api/speech/synthesize": { blob: async () => "WAV" },
  "/api/speech/pronunciation": (path, options) => (options.method === "PUT"
    ? { ...STATE, mine: options.body.entries.map((e) => ({ ...e, ipa: "", language: "" })) } : STATE) });
const box = new FakeNode("details");
await renderPronunciationEditor(box, client);
await radios(box)[1].dispatch("change");                         // the shared entries: read-only for a user
const sharedView = { add: buttonsNamed(box, "Add a word").length, disabled: off(inputs(box)[0]),
  pattern: box.textContent.includes("Pattern") };
await radios(box)[0].dispatch("change");
await buttonsNamed(box, "Add a word")[0].click();
const [word, say] = inputs(box);
word.value = "GPU"; await word.dispatch("input");
say.value = "scheda"; await say.dispatch("input");
const unsaved = box.textContent.includes("Unsaved changes");
await buttonsNamed(box, "Listen")[0].click(); await tick();
const sentence = inputs(box).at(-1);
sentence.value = "La GPU"; await buttonsNamed(box, "Listen").at(-1).click(); await tick();
const said = box.textContent.includes("Said as: La scheda");
await buttonsNamed(box, "Save")[0].click(); await tick();
console.log(JSON.stringify({ sharedView, unsaved, calls: client.calls, said, saved: !box.textContent.includes("Unsaved changes") }));
""")
    assert out["sharedView"] == {"add": 0, "disabled": True, "pattern": False}
    assert out["unsaved"] and out["said"] and out["saved"]
    calls = [(c["method"], c["path"], c["body"]) for c in out["calls"]]
    entry = {"word": "GPU", "say": "scheda", "ipa": "", "language": "", "whole_word": True, "match_case": False,
             "regex": False, "on": True}
    draft = {"scope": "mine", "entries": [entry]}
    assert calls[0] == ("GET", "/api/speech/pronunciation", None)
    listen = calls[1]
    assert listen[:2] == ("POST", "/api/speech/synthesize") and listen[2]["text"] == "GPU"
    assert listen[2]["voice"] == "paola" and listen[2]["pronunciation"] == draft
    assert calls[2] == ("POST", "/api/speech/pronunciation/preview", {"text": "La GPU", "language": "en", "pronunciation": draft})
    assert calls[3][1] == "/api/speech/synthesize" and calls[3][2]["text"] == "La GPU"
    assert calls[4] == ("PUT", "/api/speech/pronunciation", {"scope": "mine", "entries": [entry]})


@needs_node
def test_removing_asks_first_and_the_owner_gets_the_pattern_switch():
    out = run_node(SETUP + """
const STATE = { everyone: [SHARED], mine: [], owner: true, limits: { everyone: 2000, mine: 500 } };
const client = fakeClient({ "/api/speech/pronunciation": STATE });
const box = new FakeNode("details");
await renderPronunciationEditor(box, client);
const opened = { shared: radios(box)[1].checked === true || radios(box)[1].attrs.checked !== undefined, pattern: box.textContent.includes("Pattern"),
  editable: !off(inputs(box)[0]) };
buttonsNamed(box, "Remove")[0].click(); await tick();          // waits for the confirmation
const confirm = layer.lastElementChild;
const asked = confirm.textContent.includes("GPU");
await buttonsNamed(confirm, "Remove").at(-1).click(); await tick(); await tick();
console.log(JSON.stringify({ opened, asked, left: inputs(box).length, calls: client.calls.length }));
""")
    assert out["opened"] == {"shared": True, "pattern": True, "editable": True}
    assert out["asked"] and out["calls"] == 1                    # removed from the draft only: nothing sent yet
    assert out["left"] == 1                                       # only the sentence field is left

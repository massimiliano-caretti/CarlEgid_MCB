"""
Voice commands that steer a running turn (components/voice_commands.js parseTurnCommand, chat_voice.js
applyTurnCommand), node with a fake DOM:

  - "stop" / "continue" / "show me the diff" in the 8 interface languages (with polite words and the wake word);
    a real request that mentions them is never caught, and the reading commands are unchanged;
  - mapped to the existing actions: Stop (only while busy), Continue (only when idle), the changes panel (event);
  - with voice commands off a spoken "stop" is a normal message; the dictation sends the chat's id.
"""

from __future__ import annotations

from tests.interface.test_slash_menu import FAKE_DOM, needs_node, run_node

PARSER_SCRIPT = """
const { parseTurnCommand, parseSpeechCommand } = await import("__JS__/components/voice_commands.js");
const phrases = __PHRASES__;
console.log(JSON.stringify({ turn: Object.fromEntries(phrases.map((p) => [p, parseTurnCommand(p)])),
  speech: parseSpeechCommand("Speak slower"), notSpeech: parseSpeechCommand("stop") }));
"""

TURN_COMMANDS = {
    "Stop!": "stop", "CarlEgid, stop.": "stop", "fermati": "stop", "Basta subito": "stop", "para": "stop",
    "Arrête": "stop", "Hör auf": "stop", "Стоп": "stop", "停止": "stop", "止めて": "stop",
    "continue": "continue", "go on please": "continue", "Vai avanti": "continue", "sigue": "continue",
    "continuez": "continue", "Mach weiter": "continue", "продолжай": "continue", "继续": "continue", "続けて": "continue",
    "Show me the diff": "diff", "fammi vedere il diff": "diff", "Fammi vedere le modifiche": "diff",
    "muéstrame los cambios": "diff", "montre-moi le diff": "diff", "Zeig mir die Änderungen": "diff",
    "mostre-me as alterações": "diff", "покажи изменения": "diff", "显示差异": "diff", "差分を見せて": "diff",
}
NOT_COMMANDS = ["why did the build stop?", "stop the server on port 8080 and restart it", "continue the story about a dragon",
                "show me the diff between these two files in the docs folder please", "the bus stop", ""]


@needs_node
def test_turn_commands_in_the_interface_languages():
    phrases = [*TURN_COMMANDS, *NOT_COMMANDS]
    out = run_node(PARSER_SCRIPT.replace("__PHRASES__", __import__("json").dumps(phrases)))
    for phrase, command in TURN_COMMANDS.items():
        assert out["turn"][phrase] == command, phrase
    for phrase in NOT_COMMANDS:
        assert out["turn"][phrase] is None, phrase
    assert out["speech"] == "slower" and out["notSpeech"] is None


CONTROLLER_SCRIPT = FAKE_DOM + """
globalThis.window = { addEventListener() {}, matchMedia: () => ({ matches: false, addEventListener() {} }), location: { origin: "x" } };
FakeNode.prototype.remove = function remove() {};
const toastLayer = new FakeNode("div");
const dispatched = [];
Object.assign(document, { addEventListener() {}, dispatchEvent: (event) => { dispatched.push(event.type); return true; },
  getElementById: (id) => (id === "toast-layer" ? toastLayer : null), title: "" });
globalThis.CustomEvent = class CustomEvent { constructor(type) { this.type = type; } };
globalThis.localStorage = { getItem: () => null, setItem() {}, removeItem() {} };
delete globalThis.navigator;
globalThis.navigator = {};
const { ChatController } = await import("__JS__/chat_controller.js");
const { appState } = await import("__JS__/state/app_state.js");
const r = {};
const calls = [];
const controller = Object.create(ChatController.prototype);
Object.assign(controller, {
  stop: async () => calls.push("stop"), continueAnswer: () => calls.push("continue"),
  applySpeechCommand: async (command) => calls.push(`speech:${command}`),
});
r.off = await controller.voiceCommand("stop");                 // voice commands off: a normal message
appState.setPreference("voiceCommands", true);
appState.set({ busy: true });
r.stopBusy = await controller.voiceCommand("Stop!");
r.continueBusy = await controller.voiceCommand("continua");    // still working: nothing sent
appState.set({ busy: false });
r.stopIdle = await controller.voiceCommand("stop");            // nothing to stop: only the confirmation
r.continueIdle = await controller.voiceCommand("vai avanti");
r.diff = await controller.voiceCommand("fammi vedere il diff");
r.speech = await controller.voiceCommand("parla più piano");
r.normal = await controller.voiceCommand("stop the server and restart it");
r.calls = calls;
r.dispatched = dispatched;
r.toasts = toastLayer.children.length;

// The dictation carries the chat's id (its project's symbols fix the text)
const { VoiceInput } = await import("__JS__/components/voice_input.js");
const sent = [];
const input = Object.create(VoiceInput.prototype);
input.client = { transcribe: async (blob, id) => { sent.push(id); return { text: "x" }; } };
appState.set({ currentConversationId: "c7" });
await input.transcribeAsking({});
appState.set({ currentConversationId: null });
await input.transcribeAsking({});
r.dictationIds = sent;
console.log(JSON.stringify(r));
"""


@needs_node
def test_turn_commands_map_to_the_existing_actions():
    out = run_node(CONTROLLER_SCRIPT)
    assert out["off"] is False
    assert all(out[key] is True for key in ("stopBusy", "continueBusy", "stopIdle", "continueIdle", "diff", "speech"))
    assert out["normal"] is False
    assert out["calls"] == ["stop", "continue", "speech:slower"]
    assert out["dispatched"] == ["carlegid:open-changes"]
    assert out["toasts"] >= 3
    assert out["dictationIds"] == ["c7", None]

"""
Voice conversation, interface side (node):

  - barge-in detector (components/barge_in.js): the reading's own echo and the room noise never fire it, ~300 ms of
    real speech does (a short word or a single click does not), the threshold follows the background (any
    microphone), headphones are more sensitive than speakers;
  - voice commands (components/voice_commands.js): "speak slower / faster / shorter / normal speed" in English and
    Italian (plus Spanish, French, German), with polite words and the wake word around them; real requests that only
    mention speed or length are never caught; "/speech <argument>" accepts the command ids;
  - reading (components/voice_output.js speakableText): emoji are never read (owner 2026-11-11), digits, €, © stay;
  - controller: with voice commands off (default) a spoken "speak slower" is sent as a normal message, with them on
    it changes the chat's reading and is not sent; the interruption is off by default; the synthesis request carries
    the chat's id only when there is one.
"""

from __future__ import annotations

import subprocess

import pytest

from tests.interface.test_slash_menu import FAKE_DOM, JS, needs_node, run_node

DETECTOR_SCRIPT = """
const { BargeInDetector } = await import("__JS__/components/barge_in.js");
function run(levels, { headphones = false, frame = 50 } = {}) {
  const detector = new BargeInDetector({ headphones });
  let firedAt = null;
  levels.forEach((level, index) => { if (firedAt === null && detector.update(level, index * frame)) firedAt = index * frame; });
  return firedAt;
}
const repeat = (value, count) => Array(count).fill(value);
// echo of the voice through the speakers, fluctuating between 0.02 and 0.05 (what echo cancellation leaves)
const echo = (count) => Array.from({ length: count }, (_, i) => 0.02 + 0.03 * Math.abs(Math.sin(i * 1.7)));
const r = {};
r.echoOnly = run(echo(200));
r.quietRoom = run(repeat(0.004, 200));
r.speechOverEcho = run([...echo(40), ...repeat(0.25, 20)]);
r.shortWord = run([...echo(40), ...repeat(0.25, 4), ...echo(40)]);
r.click = run([...echo(40), 0.9, ...echo(40)]);
r.speechWithDip = run([...echo(40), ...repeat(0.25, 3), 0.03, ...repeat(0.25, 5)]);
// loud room: the threshold rises with the background, a level that is speech in a quiet room is not speech here
r.loudBackground = run([...repeat(0.08, 60), ...repeat(0.15, 20)]);
r.loudBackgroundShout = run([...repeat(0.08, 60), ...repeat(0.5, 20)]);
// a moderate voice: heard with headphones, not with speakers (where the echo could be mistaken for it)
r.moderateSpeakers = run([...repeat(0.01, 40), ...repeat(0.045, 20)]);
r.moderateHeadphones = run([...repeat(0.01, 40), ...repeat(0.045, 20)], { headphones: true });
r.warmup = run(repeat(0.3, 6));     // speech in the first frames only teaches the background
console.log(JSON.stringify(r));
"""


@needs_node
def test_barge_in_detector():
    out = run_node(DETECTOR_SCRIPT)
    assert out["echoOnly"] is None and out["quietRoom"] is None
    assert out["speechOverEcho"] is not None
    assert 2000 + 300 <= out["speechOverEcho"] <= 2000 + 450              # about 300 ms of sustained speech
    assert out["shortWord"] is None and out["click"] is None
    assert out["speechWithDip"] is not None                              # one quieter frame inside a word is fine
    assert out["loudBackground"] is None and out["loudBackgroundShout"] is not None
    assert out["moderateSpeakers"] is None and out["moderateHeadphones"] is not None
    assert out["warmup"] is None


PARSER_SCRIPT = """
const { parseSpeechCommand, speechCommandFrom } = await import("__JS__/components/voice_commands.js");
const phrases = __PHRASES__;
const r = { parsed: Object.fromEntries(phrases.map((p) => [p, parseSpeechCommand(p)])),
  slash: ["slower", "RESET", " shorter ", "parla più piano", "louder", ""].map(speechCommandFrom) };
console.log(JSON.stringify(r));
"""

COMMANDS = {
    "Speak slower": "slower", "speak more slowly please": "slower", "CarlEgid, slow down.": "slower",
    "Ehi CarlEgid, parla più piano": "slower",
    "Parla più lentamente": "slower", "parla un po' più piano per favore": "slower", "Più lento!": "slower",
    "rallenta": "slower", "habla más despacio": "slower", "Parle plus lentement s'il te plaît": "slower",
    "Sprich langsamer bitte": "slower",
    "Speak faster": "faster", "talk a bit quicker": "faster", "Parla più veloce": "faster", "accelera": "faster",
    "Parle plus vite": "faster", "sprich schneller": "faster",
    "Be shorter": "shorter", "shorter answers please": "shorter", "keep it brief": "shorter",
    "Sii più breve": "shorter", "risposte più brevi": "shorter", "rispondi più sintetico": "shorter",
    "sé más breve": "shorter", "réponses plus courtes": "shorter",
    "longer answers": "longer", "risposte più dettagliate": "longer",
    "Normal speed": "reset", "speak normally": "reset", "Velocità normale": "reset", "parla normalmente": "reset",
    "reset the voice": "reset", "vitesse normale": "reset",
}
NOT_COMMANDS = [
    "why is light faster than sound?", "speak slower when you explain the derivative to my son", "slower than what?",
    "come si dice parla più lentamente in inglese", "dimmi una ricetta più breve della precedente", "",
    "the shorter path in a graph", "can you read the file faster.py", "normal", "faster horses than cars",
]


@needs_node
def test_voice_command_parser():
    phrases = list(COMMANDS) + NOT_COMMANDS
    import json
    out = run_node(PARSER_SCRIPT.replace("__PHRASES__", json.dumps(phrases)))
    for phrase, command in COMMANDS.items():
        assert out["parsed"][phrase] == command, phrase
    for phrase in NOT_COMMANDS:
        assert out["parsed"][phrase] is None, phrase
    assert out["slash"] == ["slower", "reset", "shorter", "slower", None, None]


CONTROLLER_SCRIPT = FAKE_DOM + """
globalThis.window = { addEventListener() {}, matchMedia: () => ({ matches: false, addEventListener() {} }), location: { origin: "x" } };
FakeNode.prototype.remove = function remove() {};
const toastLayer = new FakeNode("div");
Object.assign(document, { addEventListener() {}, getElementById: (id) => (id === "toast-layer" ? toastLayer : null), title: "" });
globalThis.localStorage = { getItem: () => null, setItem() {}, removeItem() {} };
delete globalThis.navigator;  // Node 21+ has a read-only one
globalThis.navigator = {};
const { ChatController } = await import("__JS__/chat_controller.js");
const { appState } = await import("__JS__/state/app_state.js");
const { VoiceOutput } = await import("__JS__/components/voice_output.js");
const r = {};
const preferences = appState.get("preferences");
r.defaults = { interrupt: preferences.voiceInterrupt, headphones: preferences.voiceHeadphones, commands: preferences.voiceCommands };

const sent = [];
const overrides = [];
const transcripts = ["Speak slower", "What time is it?", ""];
const controller = Object.create(ChatController.prototype);
Object.assign(controller, {
  voiceMode: true,
  composer: { setMicState() {}, setVoiceModeState() {} },
  voiceInput: { recording: false, starting: false, listen: async () => transcripts.shift() || "" },
  client: { speechOverride: async (id, command) => { overrides.push([id, command]); return { speech_override: { speed: 0.85 } }; } },
  send: async ({ text }) => { sent.push(text); controller.voiceMode = transcripts.length > 0; },
  setStatus() {},
  ensureConversation: async () => "c1",
  bargeIn: { started: 0, start() { this.started += 1; }, stop() {} },
});
await controller.listenAndSend();                  // voice commands off: "Speak slower" is a normal message
r.offSent = [...sent];
r.offOverrides = overrides.length;
controller.startBargeIn();                         // interruption off: no microphone watch
r.offMonitor = controller.bargeIn.started;

appState.setPreference("voiceCommands", true);
appState.setPreference("voiceInterrupt", "reading");
sent.length = 0;
transcripts.splice(0, transcripts.length, "Parla più lentamente", "What time is it?");
controller.voiceMode = true;
await controller.listenAndSend();                  // the command is applied, CarlEgid listens again, then sends
await new Promise((resolve) => setTimeout(resolve, 20));
r.onSent = [...sent];
r.onOverrides = overrides;
r.toasts = toastLayer.children.map((node) => node.textContent);
controller.voiceMode = true;
controller.startBargeIn();
r.onMonitor = controller.bargeIn.started;
controller.voiceMode = false;
controller.startBargeIn();                         // only in the voice conversation
r.notVoiceMode = controller.bargeIn.started;

// The synthesis carries the chat's id only when there is one
const bodies = [];
const client = { synthesize: async (text, voice, options) => { bodies.push(options.conversationId ?? null); return null; } };
const output = new VoiceOutput(client, () => "paola");
await output.synthesize("hello");
output.getConversationId = () => "c9";
await output.synthesize("hello");
r.conversationIds = bodies;
console.log(JSON.stringify(r));
"""


@needs_node
def test_controller_voice_commands_and_interrupt_off_by_default():
    out = run_node(CONTROLLER_SCRIPT)
    assert out["defaults"] == {"interrupt": "off", "headphones": False, "commands": False}
    assert out["offSent"] == ["Speak slower"] and out["offOverrides"] == 0
    assert out["offMonitor"] == 0
    assert out["onOverrides"] == [["c1", "slower"]]
    assert out["onSent"] == ["What time is it?"]
    assert out["toasts"] and "0.85" in out["toasts"][-1]                 # visible confirmation
    assert out["onMonitor"] == 1 and out["notVoiceMode"] == 1
    assert out["conversationIds"] == [None, "c9"]


@needs_node
@pytest.mark.parametrize("name", ["components/barge_in.js", "components/voice_commands.js", "components/voice_output.js",
                                  "components/settings_panel.js", "components/slash_commands.js", "chat_controller.js",
                                  "api/engine_client.js", "state/app_state.js", "main.js"])
def test_changed_scripts_parse(name):
    result = subprocess.run(["node", "--check", str(JS / name)], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr


EMOJI_SCRIPT = r"""
const { speakableText } = await import("__JS__/components/voice_output.js");
console.log(JSON.stringify([
  "Ciao! 😊 Come stai?", "👍🏽 ok", "Bandiera 🇮🇹 e 🏴\u{E0067}\u{E0062}\u{E0073}\u{E0063}\u{E0074}\u{E007F} fine",
  "famiglia 👨\u200d👩\u200d👧 sì", "tasto 1\ufe0f\u20e3", "❤\ufe0f ☀\ufe0f ✨ 🚀",
  "Costa 12,50 € ©2026 ™ ‼ x → y 0123456789", "Привет 你好 ñ",
].map(speakableText)));
"""


@needs_node
def test_emoji_are_never_read_aloud():
    assert run_node(EMOJI_SCRIPT) == [
        "Ciao! Come stai?", "ok", "Bandiera e fine", "famiglia sì", "tasto 1", "",
        "Costa 12,50 € ©2026 ™ ‼ x → y 0123456789", "Привет 你好 ñ"]

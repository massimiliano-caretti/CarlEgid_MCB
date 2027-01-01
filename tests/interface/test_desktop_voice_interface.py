"""
The Desktop voice in the top bar (components/desktop_voice.js, DESK-10; node with the small fake DOM of
test_review_interface.py, a fake WebSocket, microphone and chat controller):

  - index.html: one #desktop-voice box in the top bar right after the mode picker, hidden; the module is imported only
    by desktop_chip.js (dynamic import, only with desktop_voice in the config); the composer (chat bar) is never touched;
  - hidden while the chat's chip is off; shown with the microphone, the file and the mute buttons when on; the
    "always listening" toggle only when the engine allows the continuous mode;
  - push-to-talk: pressing stops CarlEgid's voice at once (barge-in), opens the socket and the microphone and tells
    the engine "press"; a partial is only shown (nothing sent); the release says "release"; a final request is sent as
    the owner's message through the chat controller, read aloud once; a "stop" is never sent as a message and stops
    the voice; "paused" shows Resume, whose click tells the engine "resume";
  - mute: nothing is listened to (the microphone button disabled, the engine told), CarlEgid's voice stops;
  - its strings live in the desktop_agent page catalog, never in the start-up one.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.interface.test_review_interface import JS, needs_node, run_node  # noqa: E402

INTERFACE = JS.parent
CHANGED_JS = ["components/desktop_voice.js", "components/desktop_chip.js", "main.js"]

SCRIPT = """
const box = mount("desktop-voice", "span"); box.hidden = true;
const { appState } = await import("__JS__/state/app_state.js");
const { startDesktopVoice } = await import("__JS__/components/desktop_voice.js");
const sockets = [];
class FakeSocket {
  constructor(url) { this.url = url; this.sent = []; this.readyState = 0; sockets.push(this);
    setTimeout(() => { this.readyState = 1; this.onopen?.(); }, 0); }
  send(data) { this.sent.push(typeof data === "string" ? JSON.parse(data) : "audio"); }
  close() { this.readyState = 3; }
  receive(event) { this.onmessage?.({ data: JSON.stringify(event) }); }
}
FakeSocket.OPEN = 1;
globalThis.WebSocket = FakeSocket;
let micOpened = 0;
Object.defineProperty(globalThis, "navigator", { configurable: true, value: { mediaDevices: { getUserMedia: async () => { micOpened += 1; return { getTracks: () => [{ stop() {} }] }; } } } });
globalThis.AudioContext = class { constructor() { this.audioWorklet = { addModule: async () => {} }; }
  createMediaStreamSource() { return { connect() {} }; } close() {} };
globalThis.AudioWorkletNode = class { constructor() { this.port = {}; } disconnect() {} };
const said = [], spoken = [];
let stopped = 0, replies = null;
const events = new EventTarget();
const controller = { send: async (message) => { said.push(message.text); }, speak: async (text) => { spoken.push(text); },
  setVoiceReplies: (value) => { replies = value; }, voiceOutput: { stop: () => { stopped += 1; }, events } };
const client = { baseUrl: "http://127.0.0.1:8780", withToken: (url) => url + "&token=t",
  conversation: async () => ({ messages: [{ role: "assistant", content: "Fatto: scorri in basso (5 scatti)." }] }),
  request: async () => ({ events: [], heard: false }) };
appState.set({ config: { desktop_voice: { continuous: false, reply: true } }, busy: false });
const voice = startDesktopVoice(client, controller);
const parts = () => Object.fromEntries(box.children.map((n) => [[...n._cls].join(" ") || n.tagName, n]));
const hiddenOff = box.hidden;
voice.update({ on: true, chat: "c-1" });
const p = parts();
const mic = p["toggle-chip desktop-voice-mic"];
const shown = { hidden: box.hidden, continuous: p["toggle-chip desktop-voice-continuous"].hidden,
  resume: p["toggle-chip desktop-voice-resume"].hidden, micTitle: mic.title };
const press = { type: "pointerdown", preventDefault() {} };
mic.dispatchEvent(press); await tick(); await tick(); await tick();
const socket = sockets[0];
const pressed = { stopped, url: socket.url, sent: [...socket.sent], micOpened, pressedAria: mic.getAttribute("aria-pressed") };
socket.receive({ event: "partial", text: "premi invio", command: "key" });
const partial = { caption: p["desktop-voice-caption"].textContent, said: [...said] };
await new Promise((r) => setTimeout(r, 300));
mic.dispatchEvent({ type: "pointerup" });
const released = socket.sent[socket.sent.length - 1];
await socket.onmessage({ data: JSON.stringify({ event: "final", decision: "goal", text: "scorri in basso", paused: false }) });
await tick();
const goal = { said: [...said], spoken: [...spoken], replies };
await socket.onmessage({ data: JSON.stringify({ event: "final", decision: "stop", text: "", paused: false }) });
const stop = { said: [...said], stopped, caption: p["desktop-voice-caption"].textContent };
socket.receive({ event: "paused", hold_ms: 1, quiet_ms: 20 });
const pausedShown = !p["toggle-chip desktop-voice-resume"].hidden;
p["toggle-chip desktop-voice-resume"].click();
const resumed = { sent: socket.sent[socket.sent.length - 1], hidden: p["toggle-chip desktop-voice-resume"].hidden };
const before = stopped;
p["icon-button desktop-voice-mute"].click();
const muted = { sent: socket.sent[socket.sent.length - 1], disabled: mic.disabled, stopped: stopped - before,
  pressed: p["icon-button desktop-voice-mute"].getAttribute("aria-pressed") };
voice.update({ on: false, chat: "c-1" });
console.log(JSON.stringify({ hiddenOff, shown, pressed, partial, released, goal, stop, pausedShown, resumed, muted,
  hiddenAgain: box.hidden }));
"""


def test_javascript_syntax():
    for name in CHANGED_JS:
        result = subprocess.run(["node", "--check", str(JS / name)], capture_output=True, text=True, timeout=30)
        assert result.returncode == 0, (name, result.stderr)


def test_the_voice_sits_next_to_the_mode_picker_never_in_the_composer():
    index = (INTERFACE / "index.html").read_text(encoding="utf-8")
    topbar = index[index.index('<header class="topbar">'):index.index("</header>", index.index('<header class="topbar">'))]
    assert '<span class="desktop-voice" id="desktop-voice" hidden></span>' in topbar
    assert index.count('id="desktop-voice"') == 1
    assert topbar.index('id="desktop-mode"') < topbar.index('id="desktop-voice"') < topbar.index('id="chat-artifacts"')
    main = (JS / "main.js").read_text(encoding="utf-8")
    assert "desktop_voice" not in main                                 # only desktop_chip.js loads it, on demand
    chip = (JS / "components" / "desktop_chip.js").read_text(encoding="utf-8")
    assert 'import("./desktop_voice.js")' in chip and "from \"./desktop_voice.js\"" not in chip
    for name in ("composer.js", "composer_menus.js", "composer_plus.js"):
        path = JS / "components" / name
        if path.exists():
            assert "desktop-voice" not in path.read_text(encoding="utf-8") and "desktop_voice" not in \
                path.read_text(encoding="utf-8"), name
    assert "desktop-voice" not in (INTERFACE / "css" / "composer.css").read_text(encoding="utf-8")


def test_its_strings_live_in_the_desktop_page_catalog():
    startup = json.loads((INTERFACE / "i18n" / "it.json").read_text(encoding="utf-8"))
    page = json.loads((INTERFACE / "i18n" / "pages" / "desktop_agent" / "it.json").read_text(encoding="utf-8"))
    for key in ("Always listening", "Talk to CarlEgid", "Mute: CarlEgid stops listening and speaking"):
        assert key in page and key not in startup, key
    assert page["Going on."] == "Proseguo."


@needs_node
def test_push_to_talk_barge_in_partials_final_stop_resume_and_mute():
    out = run_node(SCRIPT)
    assert out["hiddenOff"] is True
    assert out["shown"]["hidden"] is False and out["shown"]["continuous"] is True and out["shown"]["resume"] is True
    assert out["shown"]["micTitle"].startswith("Talk to CarlEgid: hold to talk")
    pressed = out["pressed"]
    assert pressed["stopped"] == 1                                # barge-in: CarlEgid's voice stops at the press
    assert pressed["url"].startswith("ws://127.0.0.1:8780/api/system/desktop-agent/voice?conversation_id=c-1")
    assert "mode=ptt" in pressed["url"] and pressed["url"].endswith("&token=t")
    assert pressed["sent"] == [{"type": "press"}] and pressed["micOpened"] == 1 and pressed["pressedAria"] == "true"
    assert out["partial"] == {"caption": "premi invio", "said": []}           # a partial is shown, never sent
    assert out["released"] == {"type": "release"}
    assert out["goal"]["said"] == ["scorri in basso"] and out["goal"]["replies"] == {"enabled": True, "count": 1}
    assert out["goal"]["spoken"] == ["Fatto: scorri in basso (5 scatti)."]   # the instant answer read aloud once
    assert out["stop"]["said"] == ["scorri in basso"] and out["stop"]["stopped"] == 2
    assert out["stop"]["caption"].startswith("Stopped by voice")
    assert out["pausedShown"] is True
    assert out["resumed"] == {"sent": {"type": "resume"}, "hidden": True}
    assert out["muted"] == {"sent": {"type": "mute", "on": True}, "disabled": True, "stopped": 1, "pressed": "true"}
    assert out["hiddenAgain"] is True

"""
Regression (live, 2026-10-06): "rispondimi a voce alle prossime due domande" -> the model wrote the answers and
claimed it had said them aloud. speak_replies turns on real-time reading of the answers in the interface.
"""

import asyncio
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from engine.agents.tool_choice.tool_selector import ToolSelector
from engine.tools.framework.base import ToolContext
from engine.tools.media.voice_reply import SpeakRepliesTool

INTERFACE_JS = Path(__file__).resolve().parents[4] / "interface" / "js"


def run(arguments, services):
    async def emit(event):
        return None

    context = ToolContext(conversation_id="c1", model_name="m", services=services, emit=emit)
    return asyncio.run(SpeakRepliesTool().run(arguments, context))


def test_tool_returns_a_voice_replies_card(services):
    on = run({"enabled": True, "count": 2}, services)
    assert on.cards[0] == {**on.cards[0], "kind": "voice_replies", "enabled": True, "count": 2} and not on.end_turn
    forever = run({"enabled": True}, services)
    assert forever.cards[0]["count"] is None
    off = run({"enabled": False}, services)
    assert off.cards[0]["enabled"] is False


@pytest.mark.parametrize("text", ["vorrei che tu adesso mi rispondessi a voce alle mie prossime due domande",
                                  "parlami ad alta voce", "please answer out loud from now on"])
def test_voice_requests_offer_speak_replies(services, text):
    selector = ToolSelector(services.tools, services.ollama, "missing-model")
    names = [t.name for t in asyncio.run(selector.select(text, True, conversation_id="c-voice"))]
    assert "speak_replies" in names


NODE_SCRIPT = r"""
globalThis.window = { addEventListener() {}, matchMedia: () => ({ matches: false, addEventListener() {} }), location: { origin: "x" } };
globalThis.document = { addEventListener() {}, getElementById: () => null, createElement: () => ({}) };
globalThis.localStorage = { getItem: () => null, setItem() {}, removeItem() {} };
delete globalThis.navigator;  // Node 21+ has a read-only one
globalThis.navigator = {};
const { ChatController } = await import("./chat_controller.js");
const c = Object.create(ChatController.prototype);
Object.assign(c, { voiceReplies: null, speakThisTurn: false, speechStreaming: false });
const r = {};
r.before = c.takeVoiceReply();
c.setVoiceReplies({ enabled: true, count: 2 });
r.ackSpoken = c.speakThisTurn;                         // the answer that switched the voice on is read too
r.turns = [c.takeVoiceReply(), c.takeVoiceReply(), c.takeVoiceReply()];
c.setVoiceReplies({ enabled: true, count: null });
r.unlimited = [c.takeVoiceReply(), c.takeVoiceReply(), c.takeVoiceReply()];
c.setVoiceReplies({ enabled: false });
r.off = c.takeVoiceReply();
console.log(JSON.stringify(r));
"""


@pytest.mark.skipif(not shutil.which("node"), reason="Node.js not installed")
def test_interface_reads_the_requested_number_of_answers():
    completed = subprocess.run(["node", "--input-type=module", "-e", NODE_SCRIPT], cwd=INTERFACE_JS,
                               capture_output=True, text=True, timeout=60)
    assert completed.returncode == 0, completed.stderr
    r = json.loads(completed.stdout.strip().splitlines()[-1])
    assert r == {"before": False, "ackSpoken": True, "turns": [True, True, False],
                 "unlimited": [True, True, True], "off": False}

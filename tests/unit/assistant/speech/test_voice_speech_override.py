"""
Per-chat speech override ("speak slower / faster / shorter", engine/assistant/speech/speech_override.py):

  - commands: speed steps clamped to the synthesis range, "shorter" / "longer", "reset" clears everything;
  - storage: remembered with the chat as JSON, {} = NULL (a chat without an override reads as before);
  - routes: /api/speech/override only on the user's own chat (a network user cannot touch another user's chat),
    /api/speech/synthesize with the chat's id reads at the chat's speed, another user's chat is ignored;
  - multi-turn chat: with no override (or outside voice mode) the prompts are byte-identical; "shorter" adds one
    line to the turn note of voice turns only, never to the system prompt.
"""

from __future__ import annotations

import asyncio
import io
import wave

import pytest
from fastapi.testclient import TestClient

from engine.core.awareness.calendar_names import CALENDAR_LABEL
from engine.assistant.speech import speech_override
from engine.assistant.speech.speech_override import SHORTER_NOTE, apply_command, normalized, synthesis_speed, turn_note


def make_wav() -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(b"\0\0" * 160)
    return buffer.getvalue()


# --------------------------------------------------------------------------- #
# Commands
# --------------------------------------------------------------------------- #

def test_commands_step_clamp_and_reset():
    assert apply_command(None, "slower") == {"speed": 0.85}
    assert apply_command({"speed": 0.85}, "slower") == {"speed": 0.7}
    assert apply_command({"speed": 0.85}, "faster") == {}                      # back to natural: nothing stored
    assert apply_command("{\"speed\": 1.9}", "faster") == {"speed": 2.0}       # clamped to the synthesis range
    low = {}
    for _ in range(10):
        low = apply_command(low, "slower")
    assert low == {"speed": 0.5}
    assert apply_command({"speed": 1.15}, "shorter") == {"speed": 1.15, "shorter": True}
    assert apply_command({"speed": 1.15, "shorter": True}, "longer") == {"speed": 1.15}
    assert apply_command({"speed": 1.15, "shorter": True}, "reset") == {}
    with pytest.raises(ValueError):
        apply_command({}, "louder")


def test_normalized_ignores_garbage():
    assert normalized(None) == {} and normalized("not json") == {} and normalized([1]) == {}
    assert normalized({"speed": "fast", "shorter": "yes"}) == {}
    assert normalized({"speed": 9}) == {"speed": 2.0}


def test_synthesis_speed_and_turn_note():
    assert synthesis_speed(0.92, {}) == 0.92 and synthesis_speed(0.92, None) == 0.92     # no override: unchanged
    assert synthesis_speed(1.0, {"speed": 0.85}) == pytest.approx(0.85)
    assert synthesis_speed(1.5, {"speed": 1.6}) == 2.0
    chat = {"speech_override": {"shorter": True}}
    assert turn_note(chat, True) == SHORTER_NOTE
    assert turn_note(chat, False) == "" and turn_note({"speech_override": {}}, True) == "" and turn_note(None, True) == ""


def test_stored_with_the_chat(services):
    store = services.conversations
    chat = store.create_conversation(model="m")
    assert chat["speech_override"] == {}
    assert store.update_conversation(chat["id"], speech_override={"speed": 0.85})["speech_override"] == {"speed": 0.85}
    assert store.update_conversation(chat["id"], speech_override={})["speech_override"] == {}
    row = services.database.query("SELECT speech_override FROM conversations WHERE id = ?", (chat["id"],))[0]
    assert row["speech_override"] is None


# --------------------------------------------------------------------------- #
# Routes
# --------------------------------------------------------------------------- #

@pytest.fixture()
def apps(isolated_settings):
    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        local.post("/api/auth/register", json={"username": "owner", "password": "secret1234-test-passphrase"})
        mario = local.post("/api/auth/register", json={"username": "mario", "password": "secret1234-test-passphrase"}).json()["token"]
        luigi = local.post("/api/auth/register", json={"username": "luigi", "password": "secret1234-test-passphrase"}).json()["token"]
        network = TestClient(app, client=("192.168.1.50", 50000))
        yield app, network, {"Authorization": f"Bearer {mario}"}, {"Authorization": f"Bearer {luigi}"}


def test_override_route_is_per_user_and_synthesis_uses_it(apps, monkeypatch):
    app, network, mario, luigi = apps
    services = app.state.services
    calls = []

    def fake_synthesize(text, voice=None, speed=1.0, pitch=1.0):
        calls.append(speed)
        return make_wav()

    monkeypatch.setattr(services.tts, "synthesize", fake_synthesize)
    monkeypatch.setattr(services.tts, "available_voices", lambda: ["paola"])
    chat = network.post("/api/conversations", json={}, headers=mario).json()

    # Luigi cannot change (nor learn about) Mario's chat
    denied = network.post("/api/speech/override", json={"conversation_id": chat["id"], "command": "slower"}, headers=luigi)
    assert denied.status_code == 404
    bad = network.post("/api/speech/override", json={"conversation_id": chat["id"], "command": "louder"}, headers=mario)
    assert bad.status_code == 400

    # Without an override the reading is exactly as before
    network.post("/api/speech/synthesize", json={"text": "Hi", "voice": "paola", "conversation_id": chat["id"]}, headers=mario)
    assert calls[-1] == 1.0
    reply = network.post("/api/speech/override", json={"conversation_id": chat["id"], "command": "slower"}, headers=mario)
    assert reply.status_code == 200 and reply.json() == {"speech_override": {"speed": 0.85}}
    network.post("/api/speech/synthesize", json={"text": "Hi", "voice": "paola", "conversation_id": chat["id"]}, headers=mario)
    assert calls[-1] == pytest.approx(0.85)
    # Luigi naming Mario's chat gets his own natural speed: the chat is ignored
    network.post("/api/speech/synthesize", json={"text": "Hi", "voice": "paola", "conversation_id": chat["id"]}, headers=luigi)
    assert calls[-1] == 1.0
    # No chat id: unchanged
    network.post("/api/speech/synthesize", json={"text": "Hi", "voice": "paola"}, headers=mario)
    assert calls[-1] == 1.0
    reset = network.post("/api/speech/override", json={"conversation_id": chat["id"], "command": "reset"}, headers=mario)
    assert reset.json() == {"speech_override": {}}


# --------------------------------------------------------------------------- #
# Multi-turn chat
# --------------------------------------------------------------------------- #

def _last_user(call) -> str:
    return next(str(m.get("content")) for m in reversed(call) if m.get("role") == "user")


def test_chat_turns_unchanged_without_override_and_shorter_in_voice_turns_only(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, make_project, runner_with_small_model

    runner, fake, _ = runner_with_small_model(services, make_project(tmp_path), enabled=False)

    async def scenario():
        chat = services.conversations.create_conversation(model=MODEL)
        for index, voice in enumerate((True, True, True, False)):
            if index == 2:      # "speak shorter" said between the second and the third voice turn
                services.conversations.update_conversation(
                    chat["id"], speech_override=speech_override.apply_command({}, "shorter"))
            fake.scripts = [{"message": {"content": "Hello there."}, "done": True}]
            events = await drain(runner.stream_turn(ChatTurnRequest(
                conversation_id=chat["id"], model=MODEL, language="en", message="Say hello", voice_mode=voice)))
            assert events[-1]["type"] == "done"
            await asyncio.gather(*runner._background, return_exceptions=True)

    asyncio.run(scenario())
    calls = [call for call in fake.calls if call and call[0].get("role") == "system"]
    assert len(calls) == 4
    systems = [str(call[0]["content"]) for call in calls]
    users = [_last_user(call) for call in calls]
    assert systems[0] == systems[1] == systems[2]                 # the system prompt never changes
    # no override: byte-identical turns, but for the Calendar line a chat gets once a day (temporal_context, calendar_known)
    assert CALENDAR_LABEL in users[0] and CALENDAR_LABEL not in users[1]
    assert "\n".join(line for line in users[0].splitlines() if CALENDAR_LABEL not in line) == users[1]
    assert SHORTER_NOTE not in users[0]
    assert SHORTER_NOTE in users[2]                               # a voice turn after "speak shorter"
    assert users[2].replace(f"\n\n{SHORTER_NOTE}", "") == users[1]     # and nothing else changed
    assert SHORTER_NOTE not in users[3]                           # the same chat typed (not voice): nothing added

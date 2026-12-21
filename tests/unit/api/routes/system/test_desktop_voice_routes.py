"""
DESK-10's routes through the real engine (engine/api/routes/system/desktop_capture.py): the Desktop voice's WebSocket
and its audio file route. Off by default (closed 4404 / 404, no config, nothing of the voice imported); the local owner
only (a network user is closed 4403 before anything is read), the chip on (4409); the microphone's PCM through the
real endpointer and recogniser (a scripted speech-to-text), its partials and final; mute drops the audio; the file
route gives the same events; a missing speech model is said, never downloaded.
"""

from __future__ import annotations

import io
import sys
import wave

import numpy as np
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from tests.support import fake_desktop_voice as fixtures
from tests.unit.api.test_web_contracts_owner_devices import _client, _ok

CHAT = "/api/system/desktop-agent/chat"
WS = "ws://127.0.0.1/api/system/desktop-agent/voice"     # the Host of this computer (the gate's DNS-rebinding check)
FILE = "/api/system/desktop-agent/voice/file"
VOICE_MODULES = ("engine.tools.desktop.voice_control", "engine.tools.desktop.voice_stream",
                 "engine.tools.desktop.voice_hold")


class FakeSTT:
    """services.stt for the voice: the script's text for the length of the WAV it gets."""

    def __init__(self, script: str, on_disk: bool = True):
        self.heard, self.on_disk, self.calls = fixtures.SCRIPTS[script][1], on_disk, 0

    def fast_model_on_disk(self) -> bool:
        return self.on_disk

    def model_name(self, quality: str = "fast") -> str:
        return "small"

    def transcribe(self, audio: bytes, language: str | None = None, quality: str = "fast") -> str:
        self.calls += 1
        with wave.open(io.BytesIO(audio), "rb") as source:
            seconds = source.getnframes() / source.getframerate()
        return next((text for at, text in reversed(self.heard) if seconds + 1e-9 >= at), "")


def _on(client, chip: bool = True, voice: bool = True) -> str:
    settings = client.app.state.services.settings
    settings.desktop_agent.enabled = True
    settings.desktop_agent.voice = voice
    chat = _ok(client.post("/api/conversations", json={}))["id"]
    if chip:
        _ok(client.put(CHAT, json={"conversation_id": chat, "on": True}))
    return chat


def _closed_with(client, url: str) -> int:
    with pytest.raises(WebSocketDisconnect) as closed:
        with client.websocket_connect(url) as socket:
            socket.receive_json()
    return closed.value.code


def _listen(socket, until: str = "final") -> list[dict]:
    events = []
    while True:
        event = socket.receive_json()
        events.append(event)
        if event["event"] == until:
            return events


def test_off_by_default_nothing_answers_and_nothing_is_imported(isolated_settings):
    for name in VOICE_MODULES:
        sys.modules.pop(name, None)
    with _client() as owner:
        chat = _ok(owner.post("/api/conversations", json={}))["id"]
        assert _ok(owner.get("/api/config"))["desktop_voice"] is None
        assert _closed_with(owner, f"{WS}?conversation_id={chat}") == 4404
        owner.app.state.services.settings.desktop_agent.enabled = True          # the agent on, the voice still off
        _ok(owner.put(CHAT, json={"conversation_id": chat, "on": True}))
        assert _ok(owner.get("/api/config"))["desktop_voice"] is None
        assert _closed_with(owner, f"{WS}?conversation_id={chat}") == 4404
        response = owner.post(FILE, data={"conversation_id": chat}, files={"audio": ("a.wav", b"RIFF", "audio/wav")})
        assert response.status_code == 404
    assert not [name for name in VOICE_MODULES if name in sys.modules]


def test_push_to_talk_gives_partials_then_the_final_goal(isolated_settings):
    with _client() as owner:
        chat = _on(owner)
        owner.app.state.services.stt = FakeSTT("scroll")
        assert _ok(owner.get("/api/config"))["desktop_voice"] == {"continuous": False, "reply": True}
        with owner.websocket_connect(f"{WS}?conversation_id={chat}&mode=continuous&language=it") as socket:
            ready = socket.receive_json()
            assert ready == {"event": "ready", "mode": "ptt", "continuous": False}     # continuous is off
            socket.send_json({"type": "press"})
            for chunk in fixtures.pcm_chunks("short_phrase.wav"):
                socket.send_bytes(chunk)
            socket.send_json({"type": "release"})
            events = _listen(socket)
        kinds = [event["event"] for event in events]
        assert kinds[0] == "speech_start" and "partial" in kinds
        final = events[-1]
        assert final["decision"] == "goal" and final["text"] == "Scorri in basso." and final["instant"] is True
        assert final["heard"] == "Scorri in basso." and final["invalidated"] is False


def test_continuous_mode_when_allowed_finds_the_utterance_by_itself(isolated_settings):
    with _client() as owner:
        chat = _on(owner)
        owner.app.state.services.settings.desktop_agent.voice_continuous = True
        owner.app.state.services.stt = FakeSTT("stop")
        with owner.websocket_connect(f"{WS}?conversation_id={chat}&mode=continuous") as socket:
            assert socket.receive_json()["mode"] == "continuous"
            for chunk in fixtures.pcm_chunks("one_word.wav"):
                socket.send_bytes(chunk)
            final = _listen(socket)[-1]
        assert final["decision"] == "stop" and final["text"] == "" and final["turn_stopped"] is False


def test_muted_nothing_is_heard(isolated_settings):
    with _client() as owner:
        chat = _on(owner)
        stt = owner.app.state.services.stt = FakeSTT("scroll")
        with owner.websocket_connect(f"{WS}?conversation_id={chat}") as socket:
            socket.receive_json()
            socket.send_json({"type": "mute", "on": True})
            assert socket.receive_json() == {"event": "muted", "on": True}
            for chunk in fixtures.pcm_chunks("short_phrase.wav"):
                socket.send_bytes(chunk)
            socket.send_json({"type": "mute", "on": False})
            assert socket.receive_json() == {"event": "muted", "on": False}
        assert stt.calls == 0


def test_the_chip_off_and_a_missing_model(isolated_settings):
    with _client() as owner:
        chat = _on(owner, chip=False)
        assert _closed_with(owner, f"{WS}?conversation_id={chat}") == 4409
        assert _closed_with(owner, f"{WS}?conversation_id=not-a-chat") == 4404
        _ok(owner.put(CHAT, json={"conversation_id": chat, "on": True}))
        owner.app.state.services.stt = FakeSTT("scroll", on_disk=False)
        with owner.websocket_connect(f"{WS}?conversation_id={chat}") as socket:
            event = socket.receive_json()
        assert event["event"] == "error" and event["code"] == "speech_model_missing"


def test_a_network_user_is_refused_before_anything(isolated_settings):
    from engine.main import create_app

    with TestClient(create_app(), client=("192.168.1.50", 50000)) as remote:
        remote.app.state.services.settings.desktop_agent.enabled = True
        remote.app.state.services.settings.desktop_agent.voice = True
        assert _closed_with(remote, f"{WS}?conversation_id=x") == 4401                  # the gate: no account
        signed = remote.post("/api/auth/register", json={"username": "network_user",
                                                         "password": "segreta123-test-passphrase"}).json()["token"]
        chat = _ok(remote.post("/api/conversations", json={}, headers={"Authorization": f"Bearer {signed}"}))["id"]
        assert _closed_with(remote, f"{WS}?conversation_id={chat}&token={signed}") == 4403   # an account: not the owner
        response = remote.post(FILE, data={"conversation_id": chat}, headers={"Authorization": f"Bearer {signed}"},
                               files={"audio": ("a.wav", b"RIFF", "audio/wav")})
        assert response.status_code == 403
        config = _ok(remote.get("/api/config", headers={"Authorization": f"Bearer {signed}"}))
        assert config.get("desktop_voice") is None


def test_an_audio_file_through_the_same_path(isolated_settings):
    with _client() as owner:
        chat = _on(owner)
        owner.app.state.services.stt = FakeSTT("correction")
        data = (fixtures.FOLDER / "two_phrases.wav").read_bytes()
        answer = _ok(owner.post(FILE, data={"conversation_id": chat, "language": "it"},
                                files={"audio": ("note.wav", data, "audio/wav")}))
        assert answer["heard"] is True
        finals = [event for event in answer["events"] if event["event"] == "final"]
        assert len(finals) == 1 and finals[0]["decision"] == "goal" and finals[0]["corrected"] is True
        assert [event["text"] for event in answer["events"] if event["event"] == "partial"][-1] == \
            "apri il documento, anzi quello di ieri"
        silence = io.BytesIO()
        with wave.open(silence, "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(16000)
            out.writeframes(np.zeros(16000, dtype="<i2").tobytes())
        quiet = _ok(owner.post(FILE, data={"conversation_id": chat},
                               files={"audio": ("q.wav", silence.getvalue(), "audio/wav")}))
        assert quiet == {"events": [], "heard": False}

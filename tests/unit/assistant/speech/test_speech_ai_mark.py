"""
LC-1 on the voices: every synthesis that leaves CarlEgid carries the machine-readable "AI-generated" mark (an ID3 tag
in its own WAV chunk: the audio frames stay the same) - the read-aloud route, the text_to_audio tool - for a network
user always, for the owner unless he turned media.ai_mark off.
"""

from __future__ import annotations

import asyncio
import io
import wave
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from engine.storage.ai_mark_formats import DIGITAL_SOURCE_TYPE

MARK = DIGITAL_SOURCE_TYPE.encode()


def _wav(frames: int = 800) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(16000)
        out.writeframes(b"\x10\x02" * frames)
    return buffer.getvalue()


def _frames(data: bytes) -> bytes:
    with wave.open(io.BytesIO(data)) as source:
        return source.readframes(source.getnframes())


@pytest.fixture()
def app(isolated_settings, monkeypatch):
    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        services = app.state.services
        monkeypatch.setattr(services.tts, "synthesize", lambda text, voice=None, speed=1.0, pitch=1.0, **_: _wav())
        monkeypatch.setattr(services.tts, "available_voices", lambda: ["paola"])
        yield app, local


def test_the_read_aloud_route_marks_the_wav(app):
    app, local = app
    settings = app.state.services.settings
    local.post("/api/auth/register", json={"username": "owner", "password": "secret1234-test-passphrase"})       # the first: admin
    token = local.post("/api/auth/register", json={"username": "mario", "password": "secret1234-test-passphrase"}).json()["token"]
    network = TestClient(app, client=("192.168.1.50", 50000))
    mario = {"Authorization": f"Bearer {token}"}
    signed_out = TestClient(app, client=("127.0.0.1", 50001))
    own = signed_out.post("/api/speech/synthesize", json={"text": "Hi", "voice": "paola"})
    assert own.status_code == 200 and MARK in own.content and _frames(own.content) == _frames(_wav())
    settings.media.ai_mark = False
    try:
        own = signed_out.post("/api/speech/synthesize", json={"text": "Hi", "voice": "paola"})
        assert own.content == _wav()                               # the owner's personal use: as the voice made it
        theirs = network.post("/api/speech/synthesize", json={"text": "Hi", "voice": "paola"}, headers=mario)
        assert theirs.status_code == 200 and MARK in theirs.content
        assert _frames(theirs.content) == _frames(_wav())
    finally:
        settings.media.ai_mark = True


def test_text_to_audio_marks_its_file(isolated_settings):
    from engine.tools.framework.base import ToolContext
    from engine.tools.media.generation import TextToAudioTool

    async def emit(_event):
        return None

    tts = SimpleNamespace(synthesize=lambda text, voice=None: _wav())
    services = SimpleNamespace(settings=isolated_settings, tts=tts)
    for restricted, switch, marked in ((False, True, True), (False, False, False), (True, False, True)):
        isolated_settings.media.ai_mark = switch
        context = ToolContext(conversation_id="lc1-speech", model_name="", services=services, emit=emit,
                              restricted=restricted)
        result = asyncio.run(TextToAudioTool().run({"text": "Ciao", "format": "wav"}, context))
        assert result.ok, result.output
        data = result.files[0].read_bytes()
        assert (MARK in data) is marked, (restricted, switch)
        assert _frames(data) == _frames(_wav())
    isolated_settings.media.ai_mark = True

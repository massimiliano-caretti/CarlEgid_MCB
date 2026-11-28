"""
The engine's side of CarlEgid's companion window for VS Code (the owner, 2026-11-21), through the real application:
  - POST /api/companion-feed/say hands the editor's events to the open windows and says how many listen (0 = none);
    owner only, like every route of his window (a signed-in network user gets 403 before anything is read);
  - GET /api/avatar-photo always asks for his face (no person: the Entity's own), ?face=carlegid or not;
  - POST /api/speech/synthesize with speaker "carlegid" reads with his own voice (speech.carlegid_voice) and without
    prosody; without it, the requested voice.
"""

from __future__ import annotations

import asyncio
import io
import wave

from fastapi.testclient import TestClient

from engine.integrations import avatar_faces
from engine.integrations.companion_feed import FEED


def _client(address: str = "127.0.0.1"):
    from engine.main import create_app

    return TestClient(create_app(), client=(address, 50000))


def _wav() -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(b"\0\0" * 160)
    return buffer.getvalue()


def test_say_reaches_the_open_windows_only(isolated_settings):
    with _client() as client:
        assert client.post("/api/companion-feed/say", json={"events": [{"kind": "start"}]}).json() == {"listening": 0}
        queue = FEED.subscribe()
        try:
            reply = client.post("/api/companion-feed/say", json={"events": [{"kind": "text", "text": "Hi."}, {"kind": "x"}]})
            assert reply.json() == {"listening": 1}
            assert queue.get_nowait() == [{"kind": "text", "text": "Hi."}]
        finally:
            FEED.unsubscribe(queue)


def test_a_spoken_request_reaches_the_listening_editor(isolated_settings):
    from engine.integrations.companion_asks import ASKS

    with _client() as client:
        assert client.post("/api/companion-feed/ask", json={"text": "run the tests"}).json() == {"delivered": False}
        queue = ASKS.subscribe()
        try:
            assert client.post("/api/companion-feed/ask", json={"text": "run the tests"}).json() == {"delivered": True}
            assert queue.get_nowait() == "run the tests"
        finally:
            ASKS.unsubscribe(queue)


def test_the_asks_stream_tells_the_windows_then_the_requests(isolated_settings):
    from engine.api.routes.devices import companion_feed as route
    from engine.integrations.companion_asks import ASKS

    class Request:
        async def is_disconnected(self):
            return False

    async def scenario():
        response = await route.companion_asks(Request())
        body = response.body_iterator
        first = await body.__anext__()
        ASKS.ask("hello there")
        second = await body.__anext__()
        await body.aclose()
        return first, second, ASKS.editors

    first, second, editors = asyncio.run(scenario())
    assert first == 'data: {"windows": 0}\n\n'
    assert second == 'data: {"ask": "hello there"}\n\n'
    assert editors == 0


def test_his_window_is_owner_only(isolated_settings):
    from engine.security.auth.access_policy import Access

    from engine.api.dependencies import get_access

    with _client() as client:
        client.app.dependency_overrides[get_access] = lambda: Access(user={"id": "u2", "role": "user"}, local=False)
        assert client.post("/api/companion-feed/say", json={"events": []}).status_code == 403
        assert client.get("/api/companion-feed/stream").status_code == 403
        assert client.post("/api/companion-feed/ask", json={"text": "hi"}).status_code == 403
        assert client.get("/api/companion-feed/asks").status_code == 403


def test_the_stream_route_registers_a_window_until_it_closes(isolated_settings):
    from engine.api.routes.devices import companion_feed as route

    class Request:
        async def is_disconnected(self):
            return False

    async def scenario():
        response = await route.companion_stream(Request())
        body = response.body_iterator
        opened = await body.__anext__()
        listening = FEED.listeners
        FEED.publish([{"kind": "start"}])
        batch = await body.__anext__()
        await body.aclose()
        return opened, listening, batch, FEED.listeners

    opened, listening, batch, after = asyncio.run(scenario())
    assert opened == ": open\n\n" and listening == 1
    assert batch == 'data: {"events": [{"kind": "start"}]}\n\n'
    assert after == 0


def test_his_face_always(isolated_settings, monkeypatch):
    seen = []
    monkeypatch.setattr(avatar_faces, "who", lambda settings, self_on: seen.append(self_on) or avatar_faces.PERSON)
    with _client() as client:
        client.get("/api/avatar-photo", params={"face": "carlegid"})
        client.get("/api/avatar-photo")
    assert seen == [False, False]                                    # no person: never a self switched on


def test_his_voice_for_speaker_carlegid(isolated_settings, monkeypatch):
    from engine.assistant.speech import voice_prosody

    voices = []
    monkeypatch.setattr(voice_prosody, "enabled", lambda settings: True)
    asked = []
    monkeypatch.setattr(voice_prosody, "for_request", lambda *args: asked.append(args) or None)
    with _client() as client:
        services = client.app.state.services
        monkeypatch.setattr(services.tts, "available_voices", lambda: ["nicola", "paola"])
        monkeypatch.setattr(services.tts, "synthesize", lambda text, voice=None, *a, **k: voices.append(voice) or _wav())
        assert client.post("/api/speech/synthesize", json={"text": "Hi", "voice": "paola", "speaker": "carlegid"}).status_code == 200
        assert not asked, "no felt state on his voice"
        assert client.post("/api/speech/synthesize", json={"text": "Hi", "voice": "paola"}).status_code == 200
    assert voices == ["nicola", "paola"]
    assert len(asked) == 1

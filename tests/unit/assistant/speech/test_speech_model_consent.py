"""
Decision D80: the fast speech recognition model is never downloaded automatically. It is loaded from the local files
only; when missing, the user is asked ONCE (online consent dialog in a chat, the microphone button's confirmation),
then it is downloaded and works offline; where nobody can answer the call is refused with the install hint
(engine/assistant/speech/speech_to_text.py, engine/assistant/speech/model_download.py, engine/api/routes/devices/speech.py).
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi import HTTPException

from engine.security.auth.access_policy import Access
from engine.security.permissions.permission_manager import ALLOW_ONCE, DENY


class FakeWhisper:
    created: list[tuple[str, dict]] = []

    def __init__(self, name, **kwargs):
        FakeWhisper.created.append((name, kwargs))
        self.name = name

    def transcribe(self, samples, **kwargs):
        return iter([SimpleNamespace(start=0.0, end=1.0, text=" hello ")]), None


@pytest.fixture()
def stt(monkeypatch, tmp_path):
    """A speech service whose fast model is NOT on disk; download_fast_model puts it there (counted)."""
    import faster_whisper

    from engine.core.settings import SpeechSettings
    from engine.assistant.speech import speech_to_text

    FakeWhisper.created = []
    on_disk = {"present": False, "downloads": 0}
    monkeypatch.setattr(faster_whisper, "WhisperModel", FakeWhisper)
    monkeypatch.setattr(speech_to_text, "local_model_path", lambda name: "/models/x" if on_disk["present"] else None)
    monkeypatch.setattr(speech_to_text, "decode_audio", lambda data: np.ones(16000, dtype=np.float32))

    def fake_download(name):
        on_disk["downloads"] += 1
        on_disk["present"] = True
        return "/models/x"

    monkeypatch.setattr(faster_whisper, "download_model", fake_download)
    service = speech_to_text.SpeechToText(SpeechSettings(), speed_file=tmp_path / "stt_speed.json")
    service.disk = on_disk
    return service


def test_missing_fast_model_is_never_downloaded_by_a_transcription(stt):
    from engine.assistant.speech.speech_to_text import SpeechModelMissing

    assert not stt.fast_model_on_disk()
    with pytest.raises(SpeechModelMissing):
        stt.transcribe(b"audio")
    assert FakeWhisper.created == [] and stt.disk["downloads"] == 0       # nothing loaded, nothing downloaded
    stt.disk["present"] = True
    assert stt.transcribe(b"audio") == "hello"
    assert FakeWhisper.created[0][1]["local_files_only"] is True          # the fast model too: local files only


def _context(services, stt, interactive=True, restricted=False):
    events = []

    async def emit(event):
        events.append(event)
        if event.type == "permission_request":
            services.permissions.resolve(event.data["request_id"], services.answer)

    async def status(text):
        events.append(SimpleNamespace(type="status", data={"text": text}))

    services.stt = stt
    return SimpleNamespace(services=services, conversation_id="d80-chat", user_id=None, interactive=interactive,
                           restricted=restricted, emit=emit, status=status), events


def test_chat_asks_once_then_the_model_is_offline(services, stt):
    from engine.assistant.speech.model_download import ensure_speech_model

    services.answer = DENY
    context, events = _context(services, stt)
    refusal = asyncio.run(ensure_speech_model(context))
    assert refusal and "Nothing was downloaded" in refusal and stt.disk["downloads"] == 0
    assert [e.data["tool"] for e in events if e.type == "permission_request"] == ["online:speech_model"]
    services.answer = ALLOW_ONCE
    assert asyncio.run(ensure_speech_model(context)) == ""
    assert stt.disk["downloads"] == 1
    asked = len([e for e in events if e.type == "permission_request"])
    assert asyncio.run(ensure_speech_model(context)) == ""                # on disk now: no dialog, no download
    assert len([e for e in events if e.type == "permission_request"]) == asked and stt.disk["downloads"] == 1


def test_unattended_and_network_turns_refuse_with_the_install_hint(services, stt):
    from engine.assistant.speech.model_download import ensure_speech_model

    services.answer = ALLOW_ONCE
    for interactive, restricted in ((False, False), (True, True)):
        context, events = _context(services, stt, interactive=interactive, restricted=restricted)
        refusal = asyncio.run(ensure_speech_model(context))
        assert "speech.stt_model_fast" in refusal and not [e for e in events if e.type == "permission_request"]
    assert stt.disk["downloads"] == 0


def test_microphone_route_answers_409_and_the_owner_download_records_the_consent(services, stt):
    from engine.domains.framework.online import store_of
    from engine.api.routes.devices import speech as routes_speech

    services.stt = stt

    class Upload:
        async def read(self, size=-1):
            return b"audio-bytes"

    async def read_upload(upload, limit):
        return b"audio-bytes"

    routes_speech.read_upload, original = read_upload, routes_speech.read_upload
    try:
        with pytest.raises(HTTPException) as error:
            asyncio.run(routes_speech.transcribe(Upload(), None, services, access=Access(user=None, local=True)))
    finally:
        routes_speech.read_upload = original
    assert error.value.status_code == 409 and error.value.headers == {"X-Speech-Model": "missing"}
    assert stt.disk["downloads"] == 0
    result = asyncio.run(routes_speech.download_model(None, services))
    assert result == {"ok": True, "downloaded": True} and stt.disk["downloads"] == 1
    assert store_of(services).granted(None, "another-chat", "speech_model") is not None   # remembered
    assert asyncio.run(routes_speech.download_model(None, services))["downloaded"] is False


def test_download_route_is_owner_only():
    from engine.api.routes.devices import speech as routes_speech
    from engine.api.dependencies import require_owner

    route = next(r for r in routes_speech.router.routes if r.path.endswith("/model/download"))
    assert any(d.dependency is require_owner for d in route.dependencies)

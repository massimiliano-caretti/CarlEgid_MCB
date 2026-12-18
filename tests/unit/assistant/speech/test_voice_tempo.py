"""
Her pace chosen by the listener (engine/assistant/speech/voice_tempo.py, the owner 2026-11-17):

  - the value: clamped to 0.5-2.0 on 0.05 steps, 1 = no choice stored, one value per user;
  - the clip of a saved voice: time-stretched with FFmpeg atempo (shorter at 1.5x, same sample rate), unchanged at
    1x or without FFmpeg;
  - routes: GET / POST /api/speech/tempo per user; /synthesize multiplies Piper's / Kokoro's speed by it, a preview
    with explicit values is never changed, another user keeps his own pace.
"""

from __future__ import annotations

import io
import shutil
import wave

import pytest
from fastapi.testclient import TestClient

from engine.assistant.speech import voice_tempo


def tone(seconds: float = 1.0, rate: int = 16000) -> bytes:
    import math

    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        frames = bytearray()
        for index in range(int(seconds * rate)):
            value = int(8000 * math.sin(2 * math.pi * 220 * index / rate))
            frames += value.to_bytes(2, "little", signed=True)
        wav.writeframes(bytes(frames))
    return buffer.getvalue()


def duration(data: bytes) -> float:
    with wave.open(io.BytesIO(data), "rb") as wav:
        return wav.getnframes() / wav.getframerate()


def test_clamp_steps_and_garbage():
    assert voice_tempo.clamp(1.23) == 1.25 and voice_tempo.clamp(0.1) == 0.5 and voice_tempo.clamp(9) == 2.0
    assert voice_tempo.clamp("fast") == 1.0 and voice_tempo.clamp(None) == 1.0 and voice_tempo.clamp(float("nan")) == 1.0


def test_stored_per_user_and_natural_removes_it(tmp_path):
    assert voice_tempo.get(tmp_path, None) == 1.0
    assert voice_tempo.set_tempo(tmp_path, None, 1.3) == 1.3
    assert voice_tempo.set_tempo(tmp_path, "mario", 0.8) == 0.8
    assert voice_tempo.get(tmp_path, None) == 1.3 and voice_tempo.get(tmp_path, "mario") == 0.8
    assert voice_tempo.get(tmp_path, "luigi") == 1.0
    voice_tempo.set_tempo(tmp_path, None, 1.0)
    assert "owner" not in (tmp_path / voice_tempo.FILE_NAME).read_text()
    (tmp_path / voice_tempo.FILE_NAME).write_text("not json")
    assert voice_tempo.get(tmp_path, "mario") == 1.0                     # a broken file reads as no choice


def test_stretch_unchanged_at_natural_pace_or_without_ffmpeg(monkeypatch):
    clip = tone(0.2)
    assert voice_tempo.stretch(clip, 1.0) is clip
    from engine.core.platform import os_support

    monkeypatch.setattr(os_support, "find_program", lambda name: None)
    assert voice_tempo.stretch(clip, 1.5) is clip


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="FFmpeg not installed")
def test_stretch_keeps_the_rate_and_shortens_the_clip():
    clip = tone(1.0)
    faster, slower = voice_tempo.stretch(clip, 1.5), voice_tempo.stretch(clip, 0.75)
    assert duration(faster) == pytest.approx(1 / 1.5, abs=0.05)
    assert duration(slower) == pytest.approx(1 / 0.75, abs=0.05)
    with wave.open(io.BytesIO(faster), "rb") as wav:
        assert wav.getframerate() == 16000                               # tempo changed, not the pitch's rate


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


def test_routes_per_user_and_synthesis_speed(apps, monkeypatch):
    app, network, mario, luigi = apps
    services = app.state.services
    calls = []

    def fake_synthesize(text, voice=None, speed=1.0, pitch=1.0):
        calls.append(speed)
        return tone(0.05)

    monkeypatch.setattr(services.tts, "synthesize", fake_synthesize)
    monkeypatch.setattr(services.tts, "available_voices", lambda: ["paola"])
    assert network.get("/api/speech/tempo", headers=mario).json() == {"tempo": 1.0}
    network.post("/api/speech/synthesize", json={"text": "Hi", "voice": "paola"}, headers=mario)
    assert calls[-1] == 1.0                                              # no choice: as before
    assert network.post("/api/speech/tempo", json={"tempo": 1.42}, headers=mario).json() == {"tempo": 1.4}
    assert network.get("/api/speech/tempo", headers=mario).json() == {"tempo": 1.4}
    network.post("/api/speech/synthesize", json={"text": "Hi", "voice": "paola"}, headers=mario)
    assert calls[-1] == pytest.approx(1.4)
    network.post("/api/speech/synthesize", json={"text": "Hi", "voice": "paola"}, headers=luigi)
    assert calls[-1] == 1.0                                              # Luigi keeps his own pace
    network.post("/api/speech/synthesize", json={"text": "Hi", "voice": "paola", "speed": 0.9}, headers=mario)
    assert calls[-1] == pytest.approx(0.9)                               # a preview's explicit speed wins

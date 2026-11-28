"""
R15.14 voice prosody and turn timing (engine/assistant/speech/voice_prosody.py, personality.voice_prosody): audio
mocked (synthetic WAVs, fake TTS engines), no model, no GPU.

  - the affect -> voice table: neutral = her natural voice, arousal drives rate / pitch / range / pauses, bounds hold;
  - the clip: the engine's leading silence cut to ONSET_S, the trailing one set, the gain, odd inputs unchanged;
  - the engines: Piper's noise_scale, Kokoro's timings moved by the cut silence;
  - the request: always None, the natural voice (CarlEgid has no person whose mood the voice follows);
  - the route: speed / pitch / expressiveness shaped, X-Prosody, the saved voice's clip shaped; off = as before.
"""

from __future__ import annotations

import asyncio
import io
import math
import wave
from types import SimpleNamespace

import pytest

from engine.assistant.speech import voice_prosody
from engine.assistant.speech.text_to_speech import TextToSpeech
from engine.assistant.speech.voice_prosody import ONSET_S, Prosody, from_affect, shape

RATE = 16000


def make_wav(lead_s: float = 0.3, tone_s: float = 0.2, tail_s: float = 0.6, channels: int = 1,
             amplitude: int = 12000, width: int = 2) -> bytes:
    tone = [int(amplitude * math.sin(2 * math.pi * 220 * i / RATE)) for i in range(int(tone_s * RATE))]
    samples = [0] * int(lead_s * RATE) + tone + [0] * int(tail_s * RATE)
    frames = b"".join(int(x).to_bytes(2, "little", signed=True) * channels for x in samples)
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(channels)
        wav.setsampwidth(width)
        wav.setframerate(RATE)
        wav.writeframes(frames if width == 2 else bytes(len(samples) * width * channels))
    return buffer.getvalue()


def read(wav_bytes: bytes) -> tuple[list[int], int, int]:
    with wave.open(io.BytesIO(wav_bytes), "rb") as wav:
        channels = wav.getnchannels()
        data = wav.readframes(wav.getnframes())
    samples = [int.from_bytes(data[i:i + 2], "little", signed=True) for i in range(0, len(data), 2)]
    return samples, channels, len(samples) // channels


def edges(samples: list[int], channels: int) -> tuple[int, int]:
    loud = [i // channels for i, x in enumerate(samples) if abs(x) > 300]
    return loud[0], loud[-1]


# --------------------------------------------------------------------------- #
# The table
# --------------------------------------------------------------------------- #

def test_neutral_affect_is_her_natural_voice():
    calm = from_affect(0.0, 0.0, 0.0)
    assert (calm.rate, calm.pitch, calm.variation, calm.gain, calm.expressiveness) == (1.0, 1.0, 1.0, 1.0, 0.0)
    assert calm.tail_s == pytest.approx(voice_prosody.TAIL_S) and calm.onset_s == ONSET_S


def test_arousal_drives_rate_pitch_range_and_pauses():
    excited, sad = from_affect(0.3, 0.8), from_affect(-0.5, -0.7)
    assert excited.rate > 1 > sad.rate and excited.pitch > 1 > sad.pitch
    assert excited.variation > 1 > sad.variation and excited.tail_s < sad.tail_s
    assert excited.gain == 1.0 and sad.gain < 1.0            # never louder (no clipping), a low state softer
    assert excited.expressiveness > 0 > sad.expressiveness
    # valence weaker than arousal: the same arousal, opposite valence -> a small difference only
    happy, angry = from_affect(0.8, 0.6), from_affect(-0.8, 0.6)
    assert 0 < happy.rate - angry.rate < excited.rate - sad.rate
    # dominance lowers the pitch (the frequency code)
    assert from_affect(0, 0, 1).pitch < 1 < from_affect(0, 0, -1).pitch


def test_bounds_and_bad_values():
    for v in (-5, 5):
        for a in (-5, 5):
            voice = from_affect(v, a, -v)
            assert 1 - voice_prosody.MAX_RATE_SHIFT <= voice.rate <= 1 + voice_prosody.MAX_RATE_SHIFT
            assert 1 - voice_prosody.MAX_PITCH_SHIFT <= voice.pitch <= 1 + voice_prosody.MAX_PITCH_SHIFT
            assert voice_prosody.MIN_RANGE <= voice.variation <= voice_prosody.MAX_RANGE
            assert voice_prosody.MIN_GAIN <= voice.gain <= 1.0
            assert voice_prosody.MIN_TAIL_S <= voice.tail_s <= voice_prosody.MAX_TAIL_S
    assert from_affect(float("nan"), float("inf"), 0.0).rate == 1.0
    assert voice_prosody.expressiveness(0.9, from_affect(0, 1)) == 1.0
    assert voice_prosody.expressiveness(None, Prosody()) == 0.5
    assert "rate=1.000" in Prosody().header()


# --------------------------------------------------------------------------- #
# The clip
# --------------------------------------------------------------------------- #

def test_shape_cuts_the_onset_and_sets_the_tail():
    voice = Prosody(tail_s=0.25)
    shaped, cut = shape(make_wav(lead_s=0.3, tail_s=0.6), voice)
    samples, channels, frames = read(shaped)
    first, last = edges(samples, channels)
    assert first / RATE == pytest.approx(ONSET_S, abs=0.003)
    assert (frames - 1 - last) / RATE == pytest.approx(0.25, abs=0.01)
    assert cut == pytest.approx(0.3 - ONSET_S, abs=0.003)


def test_shape_keeps_a_short_onset_stereo_and_gain():
    shaped, cut = shape(make_wav(lead_s=0.01, tail_s=0.0, channels=2), Prosody(gain=0.5, tail_s=0.3))
    samples, channels, frames = read(shaped)
    assert channels == 2 and cut == 0.0
    assert max(abs(x) for x in samples) <= 6001
    assert edges(samples, channels)[0] / RATE == pytest.approx(0.01, abs=0.003)


def test_shape_leaves_odd_clips_unchanged():
    silent = make_wav(tone_s=0.0)
    assert shape(silent, Prosody()) == (silent, 0.0)
    eight_bit = make_wav(width=1)
    assert shape(eight_bit, Prosody()) == (eight_bit, 0.0)
    assert shape(b"not a wav", Prosody()) == (b"not a wav", 0.0)


# --------------------------------------------------------------------------- #
# The engines
# --------------------------------------------------------------------------- #

def test_piper_noise_scale_follows_the_range():
    pytest.importorskip("piper.config")
    voice = SimpleNamespace(config=SimpleNamespace(length_scale=1.0, noise_scale=0.6))
    assert TextToSpeech._synthesis_config(voice, 1.0, 1.0) is None                    # as before
    assert TextToSpeech._synthesis_config(voice, 1.0, 1.0, 1.0) is None
    varied = TextToSpeech._synthesis_config(voice, 1.1, 1.0, 1.2)
    assert varied.noise_scale == pytest.approx(0.72) and varied.length_scale == pytest.approx(1 / 1.1)
    assert TextToSpeech._synthesis_config(voice, 1.1, 1.0).noise_scale is None        # off: the voice's own


class FakeKokoro:
    installed = True

    def __init__(self, wav: bytes):
        self.wav, self.speeds = wav, []

    def synthesize(self, text, code, speed):
        self.speeds.append(speed)
        return self.wav

    def synthesize_timed(self, text, code, speed, timings=True):
        self.speeds.append(speed)
        return self.wav, {"phonemes": ["a"], "start": 0.3, "durations": [0.2]}


def kokoro_tts(wav: bytes) -> tuple[TextToSpeech, FakeKokoro]:
    settings = SimpleNamespace(tts_voices={}, kokoro_voices={"sara": "if_sara"}, tts_default_voice="sara",
                               tts_idle_s=0)
    tts = TextToSpeech(settings)
    tts._kokoro_worker = FakeKokoro(wav)
    return tts, tts._kokoro_worker


def test_kokoro_without_prosody_is_unchanged():
    wav = make_wav()
    tts, _ = kokoro_tts(wav)
    assert tts.synthesize("Ciao", "sara") == wav


def test_kokoro_timings_move_with_the_cut_silence(monkeypatch):
    from engine.integrations.lipsync import store

    noted = []
    monkeypatch.setattr(store, "note_timings", lambda audio, timings: noted.append((audio, timings)))
    tts, worker = kokoro_tts(make_wav(lead_s=0.3))
    audio = tts.synthesize("Ciao", "sara", 1.05, 1.0, phoneme_timings=True, prosody=Prosody(rate=1.05))
    assert worker.speeds == [pytest.approx(1.05)]
    assert noted and noted[0][0] == audio
    assert noted[0][1]["start"] == pytest.approx(ONSET_S, abs=0.003)          # 0.3 s of silence, 0.27 s cut


# --------------------------------------------------------------------------- #
# The request
# --------------------------------------------------------------------------- #

def test_for_request_is_always_the_natural_voice():
    settings = SimpleNamespace(personality=SimpleNamespace(voice_prosody=True))
    services = SimpleNamespace(settings=settings)
    assert voice_prosody.for_request(services, None, True, None) is None
    assert voice_prosody.for_request(services, None, True, "assistant", now=1000.0) is None
    assert voice_prosody.for_request(services, None, True, None, explicit=True) is None


# --------------------------------------------------------------------------- #
# The route
# --------------------------------------------------------------------------- #

class FakeTTS:
    def __init__(self):
        self.calls = []

    def available_voices(self):
        return ["paola"]

    def synthesize(self, text, voice=None, speed=1.0, pitch=1.0, **extra):
        self.calls.append((speed, pitch, extra))
        return make_wav()


def route_services(tts: FakeTTS) -> SimpleNamespace:
    return SimpleNamespace(personas=None, conversations=None, tts=tts, settings=SimpleNamespace())


def test_route_shapes_her_voice_and_says_so():
    from engine.api.routes.devices.speech import SynthesisRequest, _synthesize

    tts = FakeTTS()
    body = SynthesisRequest(text="Ciao", voice="paola")
    plain = asyncio.run(_synthesize(body, None, route_services(tts)))
    assert tts.calls[-1] == (1.0, 1.0, {}) and "x-prosody" not in plain.headers            # off: as before
    voice = from_affect(0.2, 0.8)
    shaped = asyncio.run(_synthesize(body, None, route_services(tts), prosody=voice))
    speed, pitch, extra = tts.calls[-1]
    assert speed == pytest.approx(voice.rate) and pitch == pytest.approx(voice.pitch)
    assert extra == {"prosody": voice} and shaped.headers["x-prosody"] == voice.header()


def test_route_shapes_a_saved_voice(monkeypatch):
    from engine.api.routes.devices import speech
    from engine.api.routes.devices.speech import SynthesisRequest, _synthesize

    seen = {}

    async def fake_speak(reference, text, language, expressiveness, engine, transcribe=None):
        seen["expressiveness"] = expressiveness
        return SimpleNamespace(wav=make_wav(lead_s=0.4), engine="chatterbox")

    monkeypatch.setattr(speech, "consented_reference", lambda *a: SimpleNamespace(parent=".", stem="me"))
    monkeypatch.setattr(speech.clone_engines, "preferred", lambda *a: "chatterbox")
    monkeypatch.setattr(speech, "speak_saved", fake_speak)
    services = route_services(FakeTTS())
    services.settings = SimpleNamespace(paths=SimpleNamespace(data_dir="."))
    body = SynthesisRequest(text="Ciao", voice=speech.SAVED_VOICE_PREFIX + "me")
    answer = asyncio.run(_synthesize(body, None, services, prosody=from_affect(0.0, 0.5)))
    samples, channels, _ = read(answer.body)
    assert edges(samples, channels)[0] / RATE == pytest.approx(ONSET_S, abs=0.003)
    assert seen["expressiveness"] == pytest.approx(0.6) and answer.headers["x-voice"] == "saved"
    assert "x-prosody" in answer.headers


def test_the_app_route_off_and_on(isolated_settings, monkeypatch):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        owner = local.post("/api/auth/register", json={"username": "owner", "password": "secret1234"}).json()["token"]
        headers = {"Authorization": f"Bearer {owner}"}
        services = app.state.services
        tts = FakeTTS()
        monkeypatch.setattr(services, "tts", tts)
        request = {"text": "Ciao", "voice": "paola"}
        off = local.post("/api/speech/synthesize", json=request, headers=headers)
        assert off.status_code == 200 and tts.calls[-1] == (1.0, 1.0, {}) and "x-prosody" not in off.headers
        monkeypatch.setattr(services.settings.personality, "voice_prosody", True)
        on = local.post("/api/speech/synthesize", json=request, headers=headers)      # no person: natural voice
        assert on.status_code == 200 and "x-prosody" not in on.headers and tts.calls[-1] == (1.0, 1.0, {})
        preview = local.post("/api/speech/synthesize", json={**request, "speed": 1.0}, headers=headers)
        assert tts.calls[-1] == (1.0, 1.0, {}) and "x-prosody" not in preview.headers

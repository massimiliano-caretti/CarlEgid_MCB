"""
Her mouth's viseme track (engine/integrations/lipsync): phonemes as mouth shapes, the audio's features, the text's
phonemes aligned to the audio, the track (m b p shut the lips, f v the lower lip on the teeth, silence at rest, eased
and bounded), her clips kept by their SHA-1, and the avatar sent the channels with the levels (the levels alone to an
avatar app that does not know them, nothing new with visemes off).
"""

from __future__ import annotations

import asyncio
import io
import wave
from types import SimpleNamespace

import numpy as np
import pytest

from engine.integrations import avatar_photo
from engine.integrations.lipsync import align, features, phonemes, store, track

RATE = 16000


def _tone(seconds: float, hz: float = 220.0, amplitude: float = 0.4) -> np.ndarray:
    t = np.arange(int(seconds * RATE)) / RATE
    voice = sum(np.sin(2 * np.pi * hz * k * t) / k for k in range(1, 12))       # a buzz rich in harmonics
    return (amplitude * voice / np.abs(voice).max()).astype(np.float32)


def _noise(seconds: float, amplitude: float = 0.2) -> np.ndarray:
    rng = np.random.default_rng(3)
    return (amplitude * rng.uniform(-1, 1, int(seconds * RATE))).astype(np.float32)


def _silence(seconds: float) -> np.ndarray:
    return np.zeros(int(seconds * RATE), np.float32)


def _wav(samples: np.ndarray) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())
    return buffer.getvalue()


# -- phonemes ---------------------------------------------------------------------------------------------------------

def test_phonemes_are_mouth_shapes_and_marks_lengthen_or_vanish():
    assert phonemes.targets("m")[0][phonemes.CHANNELS.index("closed")] == 1.0
    assert phonemes.targets("f")[0][phonemes.CHANNELS.index("teeth")] == 1.0
    assert phonemes.targets("u")[0][phonemes.CHANNELS.index("round")] == 1.0
    assert phonemes.targets("i")[0][phonemes.CHANNELS.index("wide")] > 0.5
    assert phonemes.targets(",")[0] == phonemes.REST and phonemes.targets("ˈ") is None
    expanded = phonemes.expand("tˈutːo, ʊn I")
    assert [s for s, _ in expanded] == ["t", "u", "t", "o", " ", "ʊ", "n", "a", "i"]   # words run together, I = a+i
    assert dict(expanded[2:3])["t"] == pytest.approx(1.6)                               # the long mark


def test_kokoro_timings_become_segments_with_marks_given_to_the_symbol_before():
    segs = phonemes.segments(" mˈaI ", [0.2, 0.05, 0.01, 0.1, 0.1, 0.3], start=-0.065)
    assert [s for _, _, s in segs] == [" ", "m", "a", "a", "i", " "]
    assert segs[0][0] == pytest.approx(-0.065)
    assert segs[1][1] - segs[1][0] == pytest.approx(0.06)                               # m + the stress mark's time
    assert segs[3][1] - segs[3][0] == pytest.approx(0.05)                               # I: two halves


# -- features and alignment -------------------------------------------------------------------------------------------

def test_features_tell_voice_from_noise_and_silence():
    f = features.frames(np.concatenate([_silence(0.2), _tone(0.3), _noise(0.3)]), RATE, 100)
    assert len(f["energy"]) == 80
    assert f["energy"][:15].max() < 0.05 and f["energy"][25:45].min() > 0.6
    assert f["voiced"][25:45].mean() > 0.6 and f["high"][55:75].mean() > 0.5        # a buzz low, a hiss high
    assert f["zcr"][55:75].mean() > 3 * f["zcr"][25:45].mean()


def test_alignment_places_a_vowel_on_the_voice_and_the_fricative_on_the_hiss():
    f = features.frames(np.concatenate([_silence(0.2), _tone(0.3), _noise(0.25), _tone(0.3), _silence(0.2)]),
                        RATE, 100)
    segs = align.align(phonemes.expand("asa"), f, 100)
    s = [seg for seg in segs if seg[2] == "s"][0]
    assert 0.45 <= s[0] <= 0.55 and 0.7 <= s[1] <= 0.8                                   # the hiss: 0.5 .. 0.75 s
    assert segs[0][2] == " " and segs[-1][2] == " "


# -- track ------------------------------------------------------------------------------------------------------------

def test_the_track_shuts_the_lips_on_m_and_rests_in_silence():
    audio = np.concatenate([_silence(0.3), _tone(0.2), _tone(0.1, amplitude=0.15), _tone(0.2), _silence(0.3)])
    timings = {"phonemes": " ama ", "durations": [0.3, 0.2, 0.1, 0.2, 0.3]}
    built = track.build(audio, RATE, timings=timings)
    assert built.source == "phonemes" and set(built.channels) == set(phonemes.CHANNELS)
    ch = {name: np.array(values) for name, values in built.channels.items()}
    assert len(ch["open"]) == 110
    assert ch["closed"][53:58].min() > 0.6 and ch["open"][53:58].max() < 0.15          # m: lips shut
    assert ch["open"][38:45].max() > 0.6                                                 # a: the jaw open
    assert ch["open"][:20].max() < 0.02 and ch["open"][-15:].max() < 0.02               # silence: at rest
    assert max(np.abs(np.diff(values)).max() for values in ch.values()) < 0.5           # eased, no jumps
    assert all(0.0 <= v <= 1.0 for values in ch.values() for v in values)


def test_without_phonemes_the_audio_alone_moves_the_jaw():
    built = track.build(np.concatenate([_silence(0.2), _tone(0.4), _silence(0.2)]), RATE)
    assert built.source == "audio"
    jaw = np.array(built.channels["open"])
    assert jaw[30:55].mean() > 0.2 and jaw[:12].max() < 0.02


def test_the_track_is_sliced_from_a_moment_of_the_clip():
    built = track.Track({"open": [0.0, 0.1, 0.2, 0.3]}, "audio")
    assert built.sliced(0.02) == {"open": [0.2, 0.3]}


# -- store ------------------------------------------------------------------------------------------------------------

def test_a_clip_is_kept_by_its_sha1_with_the_voices_own_timings():
    store.clear()
    wav = _wav(np.concatenate([_silence(0.2), _tone(0.3), _silence(0.2)]))
    store.note_timings(wav, {"phonemes": " a ", "durations": [0.2, 0.3, 0.2]})
    name = store.remember(wav, "a", "it")
    assert name == store.audio_id(wav) and len(name) == 40
    found = store.track_for(name, wait_s=5)
    assert found is not None and found.source == "phonemes"
    assert store.track_for("unknown") is None and store.track_for(None) is None
    other = _wav(_tone(0.2, hz=300))
    assert store.remember(other, "a", "it", align=False) is None                       # no timings, no alignment
    for i in range(store.KEEP + 2):                                                       # bounded
        store.remember(_wav(_tone(0.05, hz=200 + i)), "", None)
    assert store.track_for(name, wait_s=0) is None
    store.clear()


# -- the avatar -------------------------------------------------------------------------------------------------------

def _sender(monkeypatch, knows_visemes=True):
    calls = []

    async def send(settings, operation, arguments):
        calls.append((operation, arguments))
        return {"ok": not ("visemes" in arguments and not knows_visemes)}
    monkeypatch.setattr(avatar_photo, "send", send)
    return calls


def test_the_avatar_gets_the_clips_visemes_with_its_levels(monkeypatch):
    calls = _sender(monkeypatch)
    channels = {name: [0.5] * 300 for name in phonemes.CHANNELS}
    monkeypatch.setattr(store, "track_for", lambda name, wait: track.Track(channels, "phonemes"))
    settings = SimpleNamespace(integrations={"avatar_photo": {"enabled": True, "lipsync_lead_s": 0.05}})
    assert asyncio.run(avatar_photo.lip_sync(settings, True, [0.3] * 200, audio_id="ab", at=1.0))
    operation, arguments = calls[-1]
    assert operation == "lip_sync" and set(arguments["visemes"]) == set(phonemes.CHANNELS)
    assert 190 <= len(arguments["levels"]) <= 195                                        # the lead: ~5 frames later
    assert all(len(values) == len(arguments["levels"]) for values in arguments["visemes"].values())


def test_an_older_avatar_app_or_visemes_off_get_the_levels_alone(monkeypatch):
    calls = _sender(monkeypatch, knows_visemes=False)
    source = {"name": "phonemes"}
    monkeypatch.setattr(store, "track_for", lambda name, wait: track.Track({"open": [0.5] * 50}, source["name"]))
    settings = SimpleNamespace(integrations={"avatar_photo": {"enabled": True}})
    assert asyncio.run(avatar_photo.lip_sync(settings, True, [0.3] * 40, audio_id="ab", at=0.0))
    assert "visemes" in calls[-2][1] and "visemes" not in calls[-1][1]                  # refused, then the levels
    for name, aligned, sent in (("audio", True, False), ("aligned", False, False), ("aligned", True, True)):
        calls.clear()
        source["name"] = name                                       # the audio alone never; aligned only when chosen
        chosen = SimpleNamespace(integrations={"avatar_photo": {"enabled": True, "visemes_aligned": aligned}})
        asyncio.run(avatar_photo.lip_sync(chosen, True, [0.3] * 40, audio_id="ab", at=0.0))
        assert ("visemes" in calls[0][1]) is sent
    calls.clear()
    off = SimpleNamespace(integrations={"avatar_photo": {"enabled": True, "visemes": False}})
    assert asyncio.run(avatar_photo.lip_sync(off, True, [0.2, 1.4, -1], delay=20, audio_id="ab", at=0.0))
    assert calls == [("lip_sync", {"levels": [0.2, 1.0, 0.0], "rate": 100, "delay": 10.0})]   # exactly as before
    assert avatar_photo.visemes_on(settings) and not avatar_photo.visemes_on(off)

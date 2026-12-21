"""
DESK-10's endpointing and streaming recogniser on the recorded fixtures (tests/fixtures/desktop_voice/): where the
utterance starts, pauses and ends; the threshold that follows the room; push-to-talk; partials one at a time; the
final ready at the endpoint (the transcription started at the pause); a file at its live offsets.
"""

from __future__ import annotations

import asyncio
import wave

import numpy as np
import pytest

from engine.tools.desktop import voice_endpoint as endpoint
from engine.tools.desktop import voice_stream as stream
from tests.support import fake_desktop_voice as fixtures


def events_of(samples: np.ndarray, **options) -> list:
    finder = endpoint.Endpointer(**options)
    found = []
    for start in range(0, len(samples), endpoint.FRAME):
        found += finder.feed(samples[start:start + endpoint.FRAME])
    return found


def test_the_fixtures_are_small_licence_clean_and_reproducible():
    total = 0
    for name in fixtures.LAYOUTS:
        path = fixtures.FOLDER / name
        with wave.open(str(path), "rb") as source:
            assert (source.getframerate(), source.getnchannels(), source.getsampwidth()) == (16000, 1, 2)
        assert path.read_bytes() == fixtures.synthesise(name)          # made by the script, byte for byte
        total += path.stat().st_size
    assert total < 300 * 1024


def test_one_utterance_with_a_hesitation_is_one_utterance():
    found = events_of(fixtures.samples("two_phrases.wav"))
    assert [event.kind for event in found] == ["onset", "pause", "resume", "pause", "end"]
    onset, *_rest, end = found
    assert 0.25 <= onset.voice_start <= 0.30 and onset.at - onset.voice_start == pytest.approx(0.12, abs=0.03)
    assert end.voice_end == pytest.approx(2.55, abs=0.05)                  # the second phrase's end
    assert end.at - end.voice_end == pytest.approx(0.6, abs=0.03)           # voice_endpoint_ms of silence


@pytest.mark.parametrize("endpoint_ms,ends", [(250, 2), (600, 1)])
def test_a_shorter_endpoint_splits_at_the_hesitation(endpoint_ms, ends):
    found = events_of(fixtures.samples("two_phrases.wav"), endpoint_ms=endpoint_ms)
    assert [event.kind for event in found].count("end") == ends


def test_silence_and_a_steady_room_noise_never_start_an_utterance():
    rng = np.random.default_rng(1)
    assert events_of(np.zeros(16000, dtype=np.float32)) == []
    hum = (0.02 * np.sin(2 * np.pi * 50 * np.arange(48000) / 16000) + rng.normal(0, 0.004, 48000)).astype(np.float32)
    assert events_of(hum) == []                                            # louder than MIN_RMS, but steady: the room
    louder = np.concatenate([hum, hum[:16000] + fixtures.samples("one_word.wav")[:16000] * 1.5])
    assert [event.kind for event in events_of(louder)][:1] == ["onset"]    # speech over it still heard


def test_push_to_talk_ends_at_the_release():
    finder = endpoint.Endpointer()
    finder.feed(fixtures.samples("one_word.wav")[:12000])
    event = finder.force_end()
    assert event.kind == endpoint.END and event.at == pytest.approx(0.75, abs=0.02)


def test_pcm_and_wav_round_trip():
    samples = fixtures.samples("one_word.wav")
    pcm = (samples * 32767).astype("<i2").tobytes()
    assert np.allclose(endpoint.pcm16_to_float(pcm), samples, atol=1e-3)
    assert endpoint.wav_bytes(samples)[:4] == b"RIFF"


# --------------------------------------------------------------------------- #
# The recogniser
# --------------------------------------------------------------------------- #

def run_file(script: str, **options):
    stt = fixtures.ScriptedSTT(script, options.pop("delay_s", 0.0))
    out: list = []

    async def onset(source):
        out.append(("onset", source))

    async def partial(text):
        out.append(("partial", text))

    async def final(text, timing):
        out.append(("final", text, timing))
    recogniser = stream.Recogniser(stt, mode=stream.FILE, offline=True, on_onset=onset, on_partial=partial,
                                   on_final=final, **options)
    asyncio.run(stream.recognise_file(fixtures.samples(fixtures.SCRIPTS[script][0]), recogniser))
    return out, stt


def test_partials_then_a_final_ready_at_the_endpoint():
    out, stt = run_file("correction")
    assert out[0] == ("onset", "file")
    assert [item[1] for item in out if item[0] == "partial"] == [
        "apri", "apri il documento", "apri il documento anzi", "apri il documento, anzi quello di ieri"]
    final = out[-1]
    assert final[:2] == ("final", "apri il documento, anzi quello di ieri")
    assert final[2].tail_used is True and final[2].final_wait_ms() < 20   # transcribed at the pause, not after
    assert final[2].voice_s == pytest.approx(2.9 + stream.PREROLL_S, abs=0.1)   # the pre-roll kept


def test_the_tail_of_a_hesitation_is_not_the_final():
    out, _stt = run_file("correction", endpoint_ms=600)
    assert [item[0] for item in out].count("final") == 1                 # the 0.3 s hesitation is inside it


def test_a_slow_recogniser_is_never_queued_behind_itself_live():
    calls: list = []

    async def slow(audio, language):
        calls.append(len(audio))
        await asyncio.sleep(0.05)
        return "scorri in basso"
    finals: list = []

    async def final(text, timing):
        finals.append((text, timing))

    async def main():
        recogniser = stream.Recogniser(slow, mode=stream.CONTINUOUS, partial_ms=100,
                                       on_partial=lambda text: asyncio.sleep(0), on_final=final)
        for start in range(0, len(fixtures.samples("short_phrase.wav")), 320):
            await recogniser.feed(fixtures.samples("short_phrase.wav")[start:start + 320])
            await asyncio.sleep(0.001)
    asyncio.run(main())
    assert finals and finals[0][0] == "scorri in basso"
    assert len(calls) <= 6                       # one at a time: far fewer than one per 100 ms of 1.5 s of audio


def test_push_to_talk_hears_only_between_press_and_release():
    stt = fixtures.ScriptedSTT("scroll")
    out: list = []

    async def final(text, timing):
        out.append(text)

    async def main():
        recogniser = stream.Recogniser(stt, mode=stream.PTT, on_final=final)
        samples = fixtures.samples("short_phrase.wav")
        await recogniser.feed(samples[:8000])                  # before the press: not heard
        assert out == [] and not recogniser.active
        await recogniser.press()
        await recogniser.feed(samples[4000:])
        await recogniser.release()
    asyncio.run(main())
    assert out == ["Scorri in basso."]


def test_a_failed_transcription_never_breaks_the_utterance():
    def broken(audio, language):
        raise RuntimeError("the model is gone")
    finals: list = []

    async def final(text, timing):
        finals.append(text)

    async def main():
        recogniser = stream.Recogniser(broken, mode=stream.FILE, offline=True, on_final=final)
        await stream.recognise_file(fixtures.samples("one_word.wav"), recogniser)
    asyncio.run(main())
    assert finals == [""]

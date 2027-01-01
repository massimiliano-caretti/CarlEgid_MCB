"""
DESK-10, live (optional): CarlEgid's REAL local speech-to-text (speech_to_text.SpeechToText, faster-whisper "small",
on the CPU, int8, Parakeet off) hears REAL speech, said by a local Piper voice into a temporary folder (never saved in
the repository), streamed in 20 ms chunks at real time through the endpointer and the recogniser, then handed to the
desktop voice and the real chat turn on the fixture app (no display, no microphone, no speakers, no GPU).

Skipped when the Piper voice, piper-tts, faster-whisper or the "small" model is not on this computer (nothing is
downloaded). Measured: the end of the utterance -> the final text, and -> the first input.
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

import numpy as np
import pytest

from tests.unit.tools.desktop.test_desktop_voice import Timed, Voice, measured
from tests.support.desktop_platform import fake_platform
from tests.unit.tools.desktop.test_instant_commands import chip, desk_env, say  # noqa: F401  (fixture)

VOICE = Path.home() / "piper-voices" / "it" / "it_IT-paola-medium.onnx"


@pytest.fixture(autouse=True)
def _fixture_desktop():
    """Live is the speech only: the desktop is the fixture app, so the platform is the confirmed fake one (the module's
    name ends in _live, so conftest.py keeps the real host, and the owner's Wayland session would refuse Diretta)."""
    with fake_platform("linux-x11") as host:
        yield host


def _missing() -> str:
    if not VOICE.is_file():
        return f"no Piper voice at {VOICE}"
    try:
        import faster_whisper  # noqa: F401
        import piper  # noqa: F401
    except ImportError as exc:
        return f"not installed: {exc.name}"
    from engine.assistant.speech.speech_to_text import local_model_path

    return "" if local_model_path("small") else "the faster-whisper 'small' model is not on this computer"


pytestmark = pytest.mark.skipif(bool(_missing()), reason=_missing() or "available")


def spoken(text: str) -> np.ndarray:
    """`text` said by the Piper voice, at 16 kHz, with 0.4 s of silence before and 1.2 s after."""
    from piper import PiperVoice

    voice = PiperVoice.load(str(VOICE))
    chunks = list(voice.synthesize(text))
    audio = np.concatenate([chunk.audio_float_array for chunk in chunks]).astype(np.float32)
    rate = chunks[0].sample_rate
    times = np.arange(0, len(audio) / rate, 1 / 16000)
    resampled = np.interp(times, np.arange(len(audio)) / rate, audio).astype(np.float32)
    return np.concatenate([np.zeros(6400, np.float32), resampled, np.zeros(19200, np.float32)])


def real_stt():
    from engine.assistant.speech.speech_to_text import SpeechToText
    from engine.core.settings.voice import SpeechSettings

    return SpeechToText(SpeechSettings(stt_model="small", stt_device="cpu", stt_compute_type="int8",
                                       stt_parakeet="off", stt_fast_idle_s=0))


async def live(voice: Voice, samples: np.ndarray, transcribe) -> float:
    """The samples at real time through the desktop voice; returns when the owner's last word ended (monotonic)."""
    from engine.tools.desktop import voice_stream

    recogniser = voice.chat.recogniser(transcribe, voice_stream.CONTINUOUS)
    step = 320
    began = time.monotonic()
    voiced = np.flatnonzero(np.abs(samples) > 0.01)
    last_word = began + (voiced[-1] + 1) / 16000
    for index, start in enumerate(range(0, len(samples), step)):
        await recogniser.feed(samples[start:start + step])
        await asyncio.sleep(max(0.0, began + (index + 1) * 0.02 - time.monotonic()))     # real time
    while recogniser.active:
        await asyncio.sleep(0.02)
    return last_word


def test_real_speech_scorri_in_basso_scrolls_with_no_model_call(desk_env):
    from engine.tools.desktop import voice_control, voice_stream

    chip(desk_env, "direct")
    desk_env.counter.calls = Timed()
    voice = Voice(desk_env)
    stt = real_stt()
    transcribe = voice_stream.stt_transcriber(stt)
    transcribe(np.zeros(16000, np.float32), "it")                  # the model loaded, as the microphone's press does
    # the real recogniser mishears now and then in ways no table can list (about 1 run in 14 on a loaded machine):
    # a second utterance is allowed, and every miss is printed; two misses in a row fail
    for attempt in range(2):
        last_word = asyncio.run(live(voice, spoken("Scorri in basso."), transcribe))
        final = voice.finals()[-1]
        if "scorri in basso" in final["text"].lower() and final["decision"] == "goal" and final["instant"]:
            break
        print(f"\nreal STT heard {final['text']!r} (attempt {attempt + 1})")
    assert "scorri in basso" in final["text"].lower()
    assert final["decision"] == "goal" and final["instant"] is True
    ended = voice_control.UTTERANCES[-1]["ended"]
    say(desk_env, final["text"])
    assert desk_env.calls.count() == 0
    assert desk_env.counter.calls == [("mousemove", "200", "150", "click", "--repeat", "5", "5")]
    to_final_ms = final["timing"]["final_wait_ms"]
    to_input_ms = (desk_env.counter.calls.at[0] - ended) * 1000
    word_to_input_ms = (desk_env.counter.calls.at[0] - last_word) * 1000
    print(f"\nreal STT (CPU): endpoint -> final {to_final_ms:.0f} ms, endpoint -> input {to_input_ms:.0f} ms, "
          f"last word -> input {word_to_input_ms:.0f} ms, stt runs {final['timing']['stt_ms']}")
    measured("end_to_input", stt="faster-whisper small cpu int8", to_final_ms=to_final_ms, to_input_ms=to_input_ms,
             word_to_input_ms=word_to_input_ms, stt_ms=final["timing"]["stt_ms"], heard=final["text"])
    assert to_input_ms < 5000


def test_real_speech_correction_is_read_whole_and_sends_nothing(desk_env):
    from engine.tools.desktop import voice_stream

    chip(desk_env, "direct")
    desk_env.counter.calls = Timed()
    voice = Voice(desk_env)
    transcribe = voice_stream.stt_transcriber(real_stt())
    for attempt in range(2):                       # one more utterance after a recogniser mishear ("in alfa")
        asyncio.run(live(voice, spoken("Scorri in basso, anzi in alto."), transcribe))
        final = voice.finals()[-1]
        if "alto" in final["text"].lower() and final["corrected"] is True:
            break
        print(f"\nreal STT heard {final['text']!r} (attempt {attempt + 1})")
    assert final["decision"] == "goal" and final["corrected"] is True and "alto" in final["text"].lower()
    if final["instant"]:                                   # the verb heard right: the corrected command alone
        assert "basso" not in final["text"].lower()
    else:                                                  # misheard: the whole utterance goes to the model
        assert "anzi" in final["text"].lower()
    assert desk_env.counter.calls == [] and desk_env.calls.count() == 0      # heard, nothing done before the turn

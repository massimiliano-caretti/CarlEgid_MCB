"""
I218 P1-1 a Stop ends a transcription at the next segment (engine/assistant/speech/speech_to_text.py): before, the
worker thread consumed every segment of a long file after the turn was gone (the model busy for minutes); the
agent loop's ProcessScope (copied into the thread by asyncio.to_thread) now stops it.
"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

from engine.assistant.speech.speech_to_text import ACCURATE
from engine.core.platform.processes import ProcessScope
from tests.unit.assistant.speech.test_speech_sttquality_choice import FakeWhisper, speech_service

TOTAL = 200


class SlowWhisper(FakeWhisper):
    produced = 0

    def transcribe(self, samples, **kwargs):
        def segments():
            for index in range(TOTAL):
                time.sleep(0.01)                             # one 30-second window decoded
                SlowWhisper.produced += 1
                yield SimpleNamespace(start=float(index), end=index + 1.0, text=f" w{index} ")
        return segments(), None


def test_a_stop_ends_the_transcription_at_the_next_segment(monkeypatch, tmp_path):
    import faster_whisper

    stt = speech_service(monkeypatch, tmp_path)
    monkeypatch.setattr(faster_whisper, "WhisperModel", SlowWhisper)
    SlowWhisper.produced = 0

    async def tool_call():
        with ProcessScope():                                 # what the agent loop opens around every tool call
            return await asyncio.to_thread(stt.transcribe, b"x", None, ACCURATE)

    async def scenario():
        task = asyncio.create_task(tool_call())
        await asyncio.sleep(0.2)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        await asyncio.sleep(0.3)                             # the thread notices at its next segment

    asyncio.run(scenario())
    assert SlowWhisper.produced < TOTAL // 2                # stopped early (~20 of 200), not run to the end
    assert stt._accurate_users == 0                          # the accurate model is not held by the stopped run


def test_without_a_stop_every_segment_is_transcribed(monkeypatch, tmp_path):
    import faster_whisper

    stt = speech_service(monkeypatch, tmp_path)
    monkeypatch.setattr(faster_whisper, "WhisperModel", SlowWhisper)
    SlowWhisper.produced = 0

    async def tool_call():
        with ProcessScope():
            return await asyncio.to_thread(stt.transcribe_segments, b"x")

    assert len(asyncio.run(tool_call())) == TOTAL

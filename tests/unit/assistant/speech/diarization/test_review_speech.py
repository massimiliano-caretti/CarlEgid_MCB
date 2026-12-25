"""Review r10b (engine/assistant/speech): indexed speaker assignment identical to the full scan; damaged transcripts; voice worker."""

from __future__ import annotations

import asyncio
import json
import random

import pytest

from engine.assistant.speech.cloned_voice import ClonedVoiceSynthesizer
from engine.assistant.speech.diarization import transcript as tr
from engine.assistant.speech.diarization.transcript import SpeakerTranscript, assign_speakers


def reference_speaker_at(start, end, turns):
    """The previous full scan of every turn."""
    best, best_overlap = None, 0.0
    for t0, t1, speaker in turns:
        overlap = tr._overlap(start, end, t0, t1)
        if overlap > best_overlap:
            best, best_overlap = speaker, overlap
    if best is not None:
        return best
    middle = (start + end) / 2
    nearest = min(turns, key=lambda t: min(abs(middle - t[0]), abs(middle - t[1])), default=None)
    if nearest is None or min(abs(middle - nearest[0]), abs(middle - nearest[1])) > tr.NEAREST_TURN_MAX_S:
        return None
    return nearest[2]


@pytest.mark.parametrize("seed", range(20))
def test_indexed_speaker_lookup_matches_the_full_scan(seed):
    rng = random.Random(seed)
    turns = []
    for _ in range(rng.randint(0, 60)):
        t0 = round(rng.uniform(0, 300), rng.choice([0, 1, 2]))
        turns.append((t0, t0 + round(rng.choice([0.0, 0.5, 2.0, rng.uniform(0, 40)]), 1), rng.randint(0, 4)))
    turns.sort()
    index = tr._TurnIndex(turns)
    for _ in range(400):
        start = round(rng.uniform(-5, 310), rng.choice([0, 1, 2]))
        end = start + rng.choice([0.0, 0.25, 1.0, rng.uniform(0, 6)])
        assert index.speaker_at(start, end) == reference_speaker_at(start, end, turns), (start, end)


def test_assignment_of_a_long_meeting_is_quick():
    turns = [(i * 4.0, i * 4.0 + 3.5, i % 3) for i in range(3000)]
    words = [(t * 0.4, t * 0.4 + 0.3, f" w{t}") for t in range(30000)]
    import time
    started = time.monotonic()
    result = assign_speakers([(0.0, 12000.0, "text", words)], turns)
    assert time.monotonic() - started < 5.0
    assert {u.speaker for u in result.utterances} == {"S1", "S2", "S3"}


def _reference_eaf_and_textgrid(transcript):
    """The exports with the previous full scans (texts of a turn read by scanning every utterance)."""
    from engine.assistant.speech.diarization import exports

    class Scan:
        def __init__(self, transcript_):
            self.transcript = transcript_

        def between(self, speaker, low, high, low_inclusive=True):
            return [u.text for u in self.transcript.utterances
                    if u.speaker == speaker and (low <= u.start if low_inclusive else low < u.start) and u.start < high]

    original = exports._SpeakerTexts
    exports._SpeakerTexts = Scan
    try:
        return exports.to_eaf(transcript), exports.to_textgrid(transcript)
    finally:
        exports._SpeakerTexts = original


@pytest.mark.parametrize("seed", range(8))
def test_indexed_exports_match_the_full_scan(seed, monkeypatch):
    from engine.assistant.speech.diarization import exports

    monkeypatch.setattr(exports, "utc_now_iso", lambda: "2026-10-11T00:00:00Z")
    rng = random.Random(seed)
    segments, clock_ = [], 0.0
    for number in range(rng.randint(1, 80)):
        length = rng.choice([0.3, 1.0, 2.5])
        segments.append((clock_, clock_ + length, f"segment {number}"))
        clock_ += length + rng.choice([0.0, 0.2, 1.5])
    turns = [(start - rng.uniform(0, 0.5), end + rng.uniform(0, 0.5), rng.randint(0, 2)) for start, end, _ in segments]
    transcript = assign_speakers(segments, turns)
    if seed % 2:                                       # an edited file: utterances out of time order
        transcript.utterances.reverse()
    assert (exports.to_eaf(transcript), exports.to_textgrid(transcript)) == _reference_eaf_and_textgrid(transcript)


def test_damaged_speaker_transcript_is_a_clear_value_error():
    with pytest.raises(ValueError, match="damaged"):
        SpeakerTranscript.from_json(json.dumps({"format": "carlegid-speakers", "speakers": [{"label": "x"}]}))
    with pytest.raises(ValueError, match="damaged"):
        SpeakerTranscript.from_json(json.dumps({"format": "carlegid-speakers", "utterances": [{"start": "a"}]}))


class FakeStream:
    def __init__(self):
        self.lines = asyncio.Queue()

    async def readline(self):
        return await self.lines.get()


class FakeStdin:
    def __init__(self):
        self.written = []

    def write(self, data):
        self.written.append(data)

    async def drain(self):
        return None

    def close(self):
        pass


class FakeProcess:
    def __init__(self):
        self.stdin, self.stdout, self.returncode, self.killed = FakeStdin(), FakeStream(), None, False

    def kill(self):
        self.killed, self.returncode = True, -9

    async def wait(self):
        return self.returncode


def test_an_abandoned_sentence_stops_the_voice_worker(tmp_path):
    python, helper = tmp_path / "python", tmp_path / "helper.py"
    python.write_text(""), helper.write_text("")
    synthesizer = ClonedVoiceSynthesizer(python=python, helper=helper)
    process = FakeProcess()

    async def started(device="cpu"):
        synthesizer._process = process

    synthesizer._ensure_started = started

    async def go():
        task = asyncio.ensure_future(synthesizer.synthesize("hello", tmp_path / "ref.wav"))
        async with asyncio.timeout(15):               # the sentence sent: it waits for the worker's answer
            while not process.stdin.written:
                await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        synthesizer._cancel_idle_timer()

    asyncio.run(go())
    # Otherwise the answer to "hello" would be read as the answer to the next sentence (one behind, for ever)
    assert process.killed and synthesizer._process is None

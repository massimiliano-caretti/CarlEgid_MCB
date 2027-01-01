"""
MIDI review (code review): scores and files that made memory or time explode before their fix.

  - create_midi scores: nested patterns, track repeats and length_s looping stop at the note limit instead of
    building millions of notes first;
  - analysis: note-on / note-off pairing is linear; a negative tick is bar 1, not a bar of the last signature;
  - synthesis: the channel gain at a tick is a binary search (thousands of CC changes x thousands of notes).
"""

from __future__ import annotations

import time

import pytest

from engine.formats.midi import smf
from engine.formats.midi.analysis import Timing, extract_notes
from engine.formats.midi.render import _gain_at
from engine.formats.midi.score import ScoreError, parse_score


def test_nested_pattern_repeats_stop_at_the_note_limit():
    patterns = {"p0": [{"pitch": "C4", "start": 0, "duration": 0.25}]}
    for level in range(1, 5):
        patterns[f"p{level}"] = [{"pattern": f"p{level - 1}", "repeat": 256}]
    score = {"patterns": patterns, "tracks": [{"notes": [{"pattern": "p4", "repeat": 256}]}]}     # 256^5 notes
    started = time.monotonic()
    with pytest.raises(ScoreError, match="too many notes"):
        parse_score(score, max_notes=2000)
    assert time.monotonic() - started < 5


def test_track_repeat_is_checked_before_the_copies():
    notes = [{"pitch": 40 + i % 40, "start": i, "duration": 1} for i in range(200)]
    started = time.monotonic()
    with pytest.raises(ScoreError, match="too many notes"):
        parse_score({"tracks": [{"notes": notes, "repeat": 256}]}, max_notes=1000)
    assert time.monotonic() - started < 5


def test_length_looping_stops_at_the_note_limit():
    notes = [{"pitch": 30 + i, "start": 0, "duration": 0.001} for i in range(90)]
    score = {"time_signature": "1/32", "tempo": 400, "length_s": 600, "tracks": [{"notes": notes}]}
    started = time.monotonic()
    with pytest.raises(ScoreError, match="too many notes"):
        parse_score(score, max_notes=5000)
    assert time.monotonic() - started < 5


def test_note_pairing_is_linear_for_stacked_notes():
    count = 200_000
    events = [smf.Event(i, "note_on", 0, (60, 100)) for i in range(count)]
    events += [smf.Event(count + i, "note_off", 0, (60, 0)) for i in range(count)]
    midi = smf.MidiFile(tracks=[smf.Track(events)])
    started = time.monotonic()
    notes = extract_notes(midi)
    assert len(notes) == count and notes[0].start == 0 and notes[0].end == count       # first in, first out
    assert time.monotonic() - started < 10


def test_bar_of_a_negative_tick_is_the_first_bar():
    midi = smf.MidiFile(tracks=[smf.Track([smf.meta_time_signature(0, 4, 4), smf.meta_time_signature(48_000, 3, 4)])])
    timing = Timing(midi)
    assert timing.bar_beat(-1) == (1, 1.0)


def test_gain_at_matches_the_last_change_before_the_tick():
    gains = [(0, 0.5), (10, 0.7), (10, 0.8), (20, 0.1)]
    assert _gain_at(None, 5) == 1.0 and _gain_at([(5, 0.3)], 4) == 1.0
    assert [_gain_at(gains, tick) for tick in (0, 9, 10, 19, 20, 99)] == [0.5, 0.5, 0.8, 0.8, 0.1, 0.1]

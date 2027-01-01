"""
The notes sung in a pitch track: runs of voiced frames that stay on one semitone.

Each frame's pitch (MIDI float) is smoothed by a running median (about 150 ms, so vibrato does not split a note) and
rounded to the nearest semitone; consecutive frames with the same rounded note form a note, bridging gaps of up to
GAP_FRAMES unvoiced frames (a consonant, a short drop). Notes shorter than min_s are dropped. The deviation of a note
is the median of the RAW frames in cents from the equal-tempered semitone (A4 = reference_a4).
"""

from __future__ import annotations

import warnings
from dataclasses import dataclass

import numpy as np

from engine.formats.midi.theory import note_name
from engine.domains.arts.music.pitch import PitchTrack, hz_to_midi

SMOOTH_FRAMES = 15
GAP_FRAMES = 3
MIN_NOTE_S = 0.12


@dataclass
class SungNote:
    midi: int
    start: float
    end: float
    cents: float                  # median deviation from the equal-tempered note
    frames: np.ndarray            # raw pitch of the voiced frames (MIDI float)

    @property
    def duration(self) -> float:
        return self.end - self.start

    @property
    def name(self) -> str:
        return note_name(self.midi)

    def to_dict(self) -> dict:
        return {"note": self.name, "midi": self.midi, "start_s": round(self.start, 2),
                "duration_s": round(self.duration, 2), "cents": round(self.cents, 1)}


def running_median(values: np.ndarray, width: int) -> np.ndarray:
    """Median over a centred window, ignoring NaN; NaN where the frame itself is NaN."""
    if width <= 1 or values.size == 0:
        return values.copy()
    half = width // 2
    padded = np.concatenate([np.full(half, np.nan), values, np.full(half, np.nan)])
    windows = np.lib.stride_tricks.sliding_window_view(padded, width)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)                 # all-NaN windows (silence)
        smooth = np.nanmedian(windows, axis=1)
    return np.where(np.isnan(values), np.nan, smooth)


def midi_curve(track: PitchTrack, a4: float = 440.0) -> np.ndarray:
    with np.errstate(invalid="ignore", divide="ignore"):
        return hz_to_midi(track.f0, a4)


def segment(track: PitchTrack, a4: float = 440.0, min_s: float = MIN_NOTE_S) -> list[SungNote]:
    raw = midi_curve(track, a4)
    smooth = running_median(raw, SMOOTH_FRAMES)
    labels = np.where(np.isnan(smooth), -1, np.round(np.nan_to_num(smooth, nan=-1.0))).astype(int)
    hop = track.hop_s
    notes: list[SungNote] = []
    current, start, last_voiced, gap = -1, 0, 0, 0
    for index in range(len(labels) + 1):
        label = labels[index] if index < len(labels) else -2
        if current >= 0 and label == current:
            last_voiced, gap = index, 0
            continue
        if current >= 0 and label == -1 and gap < GAP_FRAMES:
            gap += 1
            continue
        if current >= 0:
            frames = raw[start:last_voiced + 1]
            frames = frames[~np.isnan(frames)]
            begin, end = start * hop, (last_voiced + 1) * hop
            if end - begin >= min_s and frames.size:
                notes.append(SungNote(int(current), float(begin), float(end), float(np.median(frames - current) * 100.0), frames))
        current, gap = (label, 0) if label >= 0 else (-1, 0)
        start = last_voiced = index
    return notes

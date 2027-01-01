"""
Intonation: a recording compared note by note with the melody it should follow.

Alignment: the recording's pitch track (engine/domains/arts/music/pitch.py) and the target melody (engine/domains/arts/music/melody.py) are put
on one clock by a global offset: either the one given, or the offset (searched in OFFSET_STEP_S steps around "first
voiced frame minus first note") where the most frames lie within half a semitone of the target, octaves folded (a man
singing a soprano line an octave lower is in tune). The octave of the singer is then the median octave difference.
Tempo is not warped: sing with the score's tempo (or a backing track / the rendered MIDI) for a fair comparison.

Per note: the frames of its middle (the first and last NOTE_EDGE of it are skipped: attacks and glides); fewer than
MIN_VOICED of them voiced = "not sung"; else the median deviation in cents from the target (A4 = reference_a4).
Within +-tolerance = in tune; beyond = sharp / flat; beyond 100 cents = a wrong note (the sung note is named).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from engine.formats.midi.theory import note_name
from engine.domains.arts.music import MusicError
from engine.domains.arts.music.melody import Melody
from engine.domains.arts.music.notes import midi_curve
from engine.domains.arts.music.pitch import PitchTrack

OFFSET_STEP_S = 0.02
SEARCH_S = 2.0
NOTE_EDGE = 0.15
MIN_VOICED = 0.3


@dataclass
class NoteResult:
    index: int
    target: int
    start: float
    duration: float
    verdict: str                      # in tune | sharp | flat | wrong note | not sung
    cents: float | None = None
    sung: int | None = None
    lyric: str = ""

    def to_dict(self) -> dict:
        item = {"n": self.index + 1, "target": note_name(self.target), "start_s": round(self.start, 2),
                "verdict": self.verdict}
        if self.cents is not None:
            item["cents"] = round(self.cents, 1)
        if self.sung is not None and self.verdict == "wrong note":
            item["sung"] = note_name(self.sung)
        if self.lyric:
            item["lyric"] = self.lyric
        return item


def _target_curve(times: np.ndarray, melody: Melody, offset: float) -> np.ndarray:
    curve = np.full(times.shape, np.nan)
    starts = np.array([n.start + offset for n in melody.notes])
    ends = np.array([n.end + offset for n in melody.notes])
    pitches = np.array([n.midi for n in melody.notes], dtype=float)
    index = np.searchsorted(starts, times, side="right") - 1
    valid = (index >= 0)
    index = np.clip(index, 0, len(starts) - 1)
    inside = valid & (times < ends[index])
    curve[inside] = pitches[index[inside]]
    return curve


def _folded(difference: np.ndarray) -> np.ndarray:
    return (difference + 6.0) % 12.0 - 6.0


def best_offset(track: PitchTrack, melody: Melody, a4: float = 440.0, search_s: float = SEARCH_S) -> tuple[float, float]:
    """(offset in seconds added to the melody's times, share of matching frames)."""
    sung = midi_curve(track, a4)
    voiced = np.nonzero(~np.isnan(sung))[0]
    if voiced.size == 0:
        raise MusicError("no voice found in the recording")
    guess = float(track.times[voiced[0]]) - melody.notes[0].start
    best = (guess, -1.0)
    for offset in np.arange(guess - search_s, guess + search_s + 1e-9, OFFSET_STEP_S):
        target = _target_curve(track.times, melody, float(offset))
        both = ~np.isnan(target) & ~np.isnan(sung)
        if not both.any():
            continue
        share = float((np.abs(_folded(sung[both] - target[both])) < 0.5).sum()) / max(1, int((~np.isnan(target)).sum()))
        if share > best[1] + 1e-9:
            best = (float(offset), share)
    return round(best[0], 3), max(0.0, best[1])


def compare(track: PitchTrack, melody: Melody, a4: float = 440.0, tolerance: float = 25.0,
            offset_s: float | None = None) -> dict:
    sung = midi_curve(track, a4)
    if offset_s is None:
        offset, share = best_offset(track, melody, a4)
    else:
        offset, share = float(offset_s), None
    target = _target_curve(track.times, melody, offset)
    both = ~np.isnan(target) & ~np.isnan(sung)
    octave = int(np.median(np.round((sung[both] - target[both]) / 12.0)) * 12) if both.any() else 0
    results: list[NoteResult] = []
    for index, note in enumerate(melody.notes):
        begin = note.start + offset + NOTE_EDGE * note.duration
        end = note.end + offset - NOTE_EDGE * note.duration
        window = (track.times >= begin) & (track.times < end)
        frames = sung[window]
        if frames.size == 0 or np.mean(~np.isnan(frames)) < MIN_VOICED:
            results.append(NoteResult(index, note.midi, note.start, note.duration, "not sung", lyric=note.lyric))
            continue
        cents = float(np.median(frames[~np.isnan(frames)] - (note.midi + octave)) * 100.0)
        if abs(cents) > 100.0:
            verdict = "wrong note"
        elif abs(cents) <= tolerance:
            verdict = "in tune"
        else:
            verdict = "sharp" if cents > 0 else "flat"
        sung_note = int(round(float(np.median(frames[~np.isnan(frames)]))))
        results.append(NoteResult(index, note.midi, note.start, note.duration, verdict, cents, sung_note, note.lyric))
    sung_results = [r for r in results if r.cents is not None and r.verdict != "wrong note"]
    counts = {verdict: sum(1 for r in results if r.verdict == verdict)
              for verdict in ("in tune", "sharp", "flat", "wrong note", "not sung")}
    summary = {"notes": len(results), **{k.replace(" ", "_"): v for k, v in counts.items()},
               "in_tune_percent": round(100.0 * counts["in tune"] / max(1, len(results) - counts["not sung"]), 1),
               "tolerance_cents": tolerance, "offset_s": offset, "octave_shift": octave,
               "aligned_share": round(share, 3) if share is not None else None}
    if sung_results:
        cents = np.array([r.cents for r in sung_results])
        summary["mean_abs_cents"] = round(float(np.mean(np.abs(cents))), 1)
        summary["mean_signed_cents"] = round(float(np.mean(cents)), 1)
        summary["tendency"] = ("sharp" if summary["mean_signed_cents"] > tolerance / 2 else
                               "flat" if summary["mean_signed_cents"] < -tolerance / 2 else "centred")
        middle = float(np.median([r.target for r in sung_results]))
        for label, group in (("low_notes", [r for r in sung_results if r.target < middle]),
                             ("high_notes", [r for r in sung_results if r.target >= middle])):
            if group:
                summary[f"{label}_mean_signed_cents"] = round(float(np.mean([r.cents for r in group])), 1)
        worst = sorted(sung_results, key=lambda r: -abs(r.cents))[:8]
        summary["worst_notes"] = [r.to_dict() for r in worst if r.verdict != "in tune"]
    return {"summary": summary, "melody": melody.summary(), "pitch_track": track.to_dict(),
            "notes": [r.to_dict() for r in results], "_results": results}


def chart(results: list[NoteResult], target: Path, tolerance: float, title: str = "") -> Path:
    """A PNG: one bar per note, cents from the target (clipped at +-100), the tolerance band shaded."""
    from PIL import Image, ImageDraw

    count = max(1, len(results))
    bar = max(4, min(28, 1500 // count))
    left, top, bottom, height = 60, 40, 300, 360
    width = max(480, left + bar * count + 20)
    image = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    scale = (bottom - top) / 200.0                                  # pixels per cent (+-100 shown)
    zero = (top + bottom) / 2
    draw.rectangle([left, zero - tolerance * scale, width - 20, zero + tolerance * scale], fill=(225, 245, 225))
    for cents in (-100, -50, 0, 50, 100):
        y = zero - cents * scale
        draw.line([left, y, width - 20, y], fill=(200, 200, 200) if cents else (90, 90, 90))
        draw.text((6, y - 6), f"{cents:+d}" if cents else "0", fill=(60, 60, 60))
    colours = {"in tune": (52, 168, 83), "sharp": (234, 67, 53), "flat": (66, 133, 244), "wrong note": (171, 71, 188),
               "not sung": (180, 180, 180)}
    label_every = max(1, int(np.ceil(36 / bar)))
    for position, result in enumerate(results):
        x = left + position * bar
        colour = colours[result.verdict]
        if result.cents is None:
            draw.rectangle([x + 1, zero - 2, x + bar - 2, zero + 2], fill=colour)
        else:
            value = max(-100.0, min(100.0, result.cents))
            y = zero - value * scale
            draw.rectangle([x + 1, min(y, zero), x + bar - 2, max(y, zero)], fill=colour)
        if position % label_every == 0:
            draw.text((x, bottom + 8), note_name(result.target), fill=(60, 60, 60))
    draw.text((left, 10), title or "Intonation: cents from the target (+ sharp, - flat)", fill=(20, 20, 20))
    draw.text((left, height - 22), "green in tune  red sharp  blue flat  purple wrong note  grey not sung",
              fill=(90, 90, 90))
    target.parent.mkdir(parents=True, exist_ok=True)
    image.save(target, "PNG")
    return target

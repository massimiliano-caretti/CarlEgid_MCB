"""
Acoustic delivery of a recording, measured with numpy on CarlEgid's decoded samples (16 kHz mono) and Whisper's word
times (docs/ARGUS.md section 7): speech rate, pauses, loudness and pitch per word, and EMPHASIS markers.

SCIENCE (what the measures mean, kept modest): emphasis and prominence in speech are carried by higher intensity,
raised or wider F0 and longer duration (Fry 1955; Terken 1991; Kochanski et al. 2005: loudness and duration predict
prominence better than F0); pauses before a word increase its salience (Goldman-Eisler 1968); arousal raises rate,
F0 and loudness (Juslin & Laukka 2003). Pitch: frame autocorrelation in 75-400 Hz (Boersma 1993, simplified), only on
voiced frames. Values are relative to the speaker's own median (z-scores, semitones), never absolute verdicts.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

RATE = 16_000
FRAME = 640                    # 40 ms analysis window for pitch
HOP = 160                      # 10 ms
F0_MIN, F0_MAX = 75.0, 400.0
VOICED = 0.45                  # normalised autocorrelation peak of a voiced frame
PAUSE_S = 0.35                 # a gap between words counted as a pause
LONG_PAUSE_S = 0.7
EMPHASIS_Z = 1.5
EMPHASIS_SEMITONES = 3.0
MAX_MARKERS = 30


@dataclass(frozen=True)
class Word:
    start: float
    end: float
    text: str


def _rms_db(chunk: np.ndarray) -> float:
    if chunk.size == 0:
        return -120.0
    return float(20 * np.log10(np.sqrt(np.mean(chunk.astype(np.float64) ** 2)) + 1e-9))


def _f0(chunk: np.ndarray) -> float | None:
    """F0 of one frame by normalised autocorrelation (None = unvoiced)."""
    if chunk.size < FRAME:
        return None
    frame = chunk[:FRAME].astype(np.float64)
    frame = frame - frame.mean()
    energy = float(np.dot(frame, frame))
    if energy < 1e-6:
        return None
    spectrum = np.fft.rfft(frame, 2 * FRAME)
    corr = np.fft.irfft(spectrum * np.conj(spectrum))[:FRAME] / energy
    low, high = int(RATE / F0_MAX), int(RATE / F0_MIN)
    lag = low + int(np.argmax(corr[low:high]))
    return RATE / lag if corr[lag] >= VOICED else None


def _word_pitch(samples: np.ndarray, word: Word) -> float | None:
    start, end = int(word.start * RATE), int(word.end * RATE)
    if end - start < FRAME:
        return None
    positions = np.linspace(start, end - FRAME, num=min(6, max(1, (end - start - FRAME) // HOP + 1))).astype(int)
    values = [f for p in positions if (f := _f0(samples[p:p + FRAME])) is not None]
    return float(np.median(values)) if values else None


def _z(values: np.ndarray, floor: float) -> np.ndarray:
    """Robust z-scores (median, MAD); the spread never below `floor`, the smallest difference that means something
    (1.5 dB of loudness, 15 ms per letter), so a very even voice does not turn noise into emphasis."""
    median = np.median(values)
    mad = max(float(np.median(np.abs(values - median)) * 1.4826), floor)
    return (values - median) / mad


def measure(samples: np.ndarray, words: list[Word]) -> dict:
    """The delivery profile: rate, pauses, per-word loudness / pitch / duration and the emphasis markers."""
    words = [w for w in words if w.end > w.start and w.text.strip()]
    duration = float(samples.size) / RATE
    if not words:
        return {"duration_s": round(duration, 1), "words": 0, "emphasis_markers": [], "pauses": [], "rate": {}}
    loud = np.array([_rms_db(samples[int(w.start * RATE):int(w.end * RATE)]) for w in words])
    pitch = [_word_pitch(samples, w) for w in words]
    letters = np.array([max(1, sum(c.isalnum() for c in w.text)) for w in words])
    per_letter = np.array([(w.end - w.start) for w in words]) / letters
    voiced = np.array([p for p in pitch if p])
    f0_median = float(np.median(voiced)) if voiced.size else None
    loud_z, length_z = _z(loud, 1.5), _z(per_letter, 0.015)
    gaps = [0.0] + [max(0.0, words[i].start - words[i - 1].end) for i in range(1, len(words))]
    markers = []
    for index, word in enumerate(words):
        reasons = []
        if loud_z[index] >= EMPHASIS_Z:
            reasons.append(f"louder (z {loud_z[index]:.1f})")
        if f0_median and pitch[index] and 12 * np.log2(pitch[index] / f0_median) >= EMPHASIS_SEMITONES:
            reasons.append(f"higher pitch (+{12 * np.log2(pitch[index] / f0_median):.1f} st)")
        if length_z[index] >= EMPHASIS_Z and letters[index] >= 3:
            reasons.append(f"lengthened (z {length_z[index]:.1f})")
        if gaps[index] >= 0.5:
            reasons.append(f"after a {gaps[index]:.1f} s pause")
        if reasons and (len(reasons) >= 2 or loud_z[index] >= 2 * EMPHASIS_Z):
            markers.append({"word": word.text.strip(), "start_s": round(word.start, 2), "end_s": round(word.end, 2),
                            "index": index, "reasons": reasons})
    markers = sorted(markers, key=lambda m: -len(m["reasons"]))[:MAX_MARKERS]
    speaking = sum(w.end - w.start for w in words) + sum(g for g in gaps if g < PAUSE_S)
    pauses = [{"before_word": words[i].text.strip(), "at_s": round(words[i - 1].end, 2), "seconds": round(g, 2)}
              for i, g in enumerate(gaps) if g >= LONG_PAUSE_S]
    return {
        "duration_s": round(duration, 1), "words": len(words),
        "rate": {"words_per_minute": round(60 * len(words) / max(1.0, words[-1].end - words[0].start), 1),
                 "articulation_words_per_minute": round(60 * len(words) / max(1.0, speaking), 1),
                 "pauses_over_0_35s": sum(1 for g in gaps if g >= PAUSE_S)},
        "pitch": {"median_hz": round(f0_median, 1) if f0_median else None,
                  "range_semitones": round(float(12 * np.log2(np.percentile(voiced, 90) / np.percentile(voiced, 10))), 1)
                  if voiced.size >= 5 else None},
        "loudness": {"median_db": round(float(np.median(loud)), 1), "range_db": round(float(np.ptp(loud)), 1)},
        "emphasis_markers": sorted(markers, key=lambda m: m["start_s"]),
        "pauses": pauses[:MAX_MARKERS],
        "method": "per-word RMS loudness, autocorrelation F0 (75-400 Hz), duration per letter; z-scores against the "
                  "speaker's median (Fry 1955; Kochanski et al. 2005)",
    }

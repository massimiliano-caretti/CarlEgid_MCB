"""
Measurements of footage, all computed:

  cuts            shot boundaries: PySceneDetect's ContentDetector when installed, else ffmpeg's scdet filter
                  (scene-change score per frame, threshold in percent); the parser of scdet's log is here
  cut statistics  shot lengths from the cut times: average shot length (ASL), median, spread, cuts per minute, the
                  length classes and the cutting rhythm minute by minute (film analysis, pacing)
  beat grid       the beats of a music track from engine/domains/arts/music (onset envelope + tempo by autocorrelation, the
                  same code as the music agent), with the phase that fits the onsets best; cut points snapped to the
                  nearest beat (cutting on the beat, music videos)
  multicam sync   the offset between two recordings of the same event from their sound: energy envelopes at 1 ms,
                  cross-correlated by FFT; the peak's sharpness is reported as the confidence
"""

from __future__ import annotations

import re
import statistics

import numpy as np

from engine.domains.arts.film import FilmError

SCDET_LINE = re.compile(r"lavfi\.scd\.score:\s*([\d.]+),\s*lavfi\.scd\.time:\s*([\d.]+)")
LENGTH_CLASSES = ((1.0, "under 1 s"), (2.0, "1-2 s"), (4.0, "2-4 s"), (8.0, "4-8 s"), (15.0, "8-15 s"),
                  (float("inf"), "over 15 s"))
ENVELOPE_RATE = 1000                  # Hz of the sync envelopes (1 ms resolution)
MAX_BEATS = 4000
# envelope frame -> onset time: a frame's flux rises when its STFT window reaches the onset (measured on click tracks)
ONSET_LAG_FRAMES = 2.25


def scdet_command(ffmpeg: str, path, threshold: float = 10.0) -> list[str]:
    return [ffmpeg, "-nostdin", "-hide_banner", "-v", "info", "-i", str(path), "-an", "-sn",
            "-vf", f"scdet=threshold={float(threshold):g}:sc_pass=0", "-f", "null", "-"]


def parse_scdet(stderr: str) -> list[dict]:
    cuts = []
    for match in SCDET_LINE.finditer(stderr):
        cuts.append({"time_s": round(float(match.group(2)), 3), "score": round(float(match.group(1)), 2)})
    return cuts


def pyscenedetect_cuts(path, threshold: float = 27.0, min_scene_len: int = 12) -> list[dict]:
    """Cuts by PySceneDetect (ContentDetector); the caller checks it is installed."""
    from scenedetect import ContentDetector, detect

    scenes = detect(str(path), ContentDetector(threshold=float(threshold), min_scene_len=int(min_scene_len)))
    return [{"time_s": round(start.get_seconds(), 3)} for start, _end in scenes[1:]]


def shot_lengths(cuts: list[float], duration: float) -> list[float]:
    points = sorted({round(float(c), 3) for c in cuts if 0 < float(c) < duration})
    bounds = [0.0, *points, float(duration)]
    return [round(b - a, 3) for a, b in zip(bounds, bounds[1:]) if b - a > 0]


def cut_statistics(cuts: list[float], duration: float) -> dict:
    if duration <= 0:
        raise FilmError("the duration of the video is unknown")
    lengths = shot_lengths(cuts, duration)
    classes = {name: 0 for _limit, name in LENGTH_CLASSES}
    for length in lengths:
        classes[next(name for limit, name in LENGTH_CLASSES if length < limit)] += 1
    per_minute = []
    minutes = int(np.ceil(duration / 60.0))
    for minute in range(minutes):
        count = sum(1 for c in cuts if minute * 60 <= c < (minute + 1) * 60)
        per_minute.append({"minute": minute + 1, "cuts": count})
    return {
        "duration_s": round(duration, 3), "shots": len(lengths), "cuts": len(lengths) - 1,
        "asl_s": round(statistics.fmean(lengths), 3), "median_s": round(statistics.median(lengths), 3),
        "stdev_s": round(statistics.pstdev(lengths), 3) if len(lengths) > 1 else 0.0,
        "shortest_s": min(lengths), "longest_s": max(lengths),
        "cuts_per_minute": round((len(lengths) - 1) / (duration / 60.0), 2),
        "length_classes": classes, "rhythm_per_minute": per_minute[:240],
        "method": "shot lengths from the detected cuts; ASL = duration / shots",
    }


def beat_grid(samples: np.ndarray, rate: float, beats_per_bar: int = 4) -> dict:
    """Beat times (s) of a music track: tempo from engine/domains/arts/music, phase fitted to the onset envelope."""
    from engine.domains.arts.music import MusicError
    from engine.domains.arts.music.analysis import ANALYSIS_RATE, onset_envelope, tempo
    from engine.domains.arts.music.pitch import decimate

    samples, rate = decimate(np.asarray(samples, dtype=np.float32), rate, ANALYSIS_RATE)
    if samples.size < rate * 3:
        raise FilmError("the music is too short (at least 3 seconds are needed)")
    envelope, hop_s = onset_envelope(samples, rate)
    try:
        beat = tempo(envelope, hop_s)
    except MusicError as exc:
        raise FilmError(str(exc)) from exc
    estimate = 60.0 / beat["bpm"] / hop_s                     # in envelope frames
    best_period, best_phase, best_score = estimate, 0.0, -1.0
    # the tempo is refined with the phase (a small tempo error drifts across a whole track)
    for period in estimate * np.linspace(0.97, 1.03, 61):
        for phase in np.arange(0.0, period, max(period / 64.0, 0.25)):
            idx = np.round(np.arange(phase, envelope.size, period)).astype(int)
            idx = idx[idx < envelope.size]
            score = float(envelope[idx].mean()) if idx.size else 0.0
            if score > best_score:
                best_period, best_phase, best_score = period, phase, score
    bpm = round(60.0 / (best_period * hop_s), 2)
    beats = (np.arange(best_phase, envelope.size, best_period) + ONSET_LAG_FRAMES) * hop_s
    beats = [round(float(b), 3) for b in beats[:MAX_BEATS]]
    bar_phase = 0
    if beats_per_bar > 1 and len(beats) >= beats_per_bar * 2:
        frames = np.round(np.array(beats) / hop_s).astype(int).clip(0, envelope.size - 1)
        strengths = envelope[frames]
        bar_phase = int(np.argmax([strengths[k::beats_per_bar].mean() for k in range(beats_per_bar)]))
    return {"bpm": bpm, "bpm_alternatives": [round(bpm / 2, 2), round(bpm * 2, 2)], "confidence": beat["confidence"],
            "beats": beats, "downbeats": beats[bar_phase::max(1, beats_per_bar)],
            "beat_s": round(60.0 / bpm, 4), "method": "engine/music onset envelope + autocorrelation tempo, "
                                                       "tempo and phase refined on the onsets"}


def snap_to_beats(cuts: list[float], beats: list[float], tolerance_s: float | None = None) -> list[dict]:
    if not beats:
        raise FilmError("no beats to snap to")
    grid = np.asarray(beats, dtype=float)
    spacing = float(np.median(np.diff(grid))) if grid.size > 1 else 1.0
    tolerance = float(tolerance_s) if tolerance_s is not None else spacing / 2
    out = []
    for cut in cuts:
        index = int(np.argmin(np.abs(grid - float(cut))))
        shift = float(grid[index] - float(cut))
        out.append({"cut_s": round(float(cut), 3), "beat_s": round(float(grid[index]), 3), "beat": index + 1,
                    "shift_s": round(shift, 3), "snapped": abs(shift) <= tolerance})
    return out


def cuts_every(beats: list[float], every: int, start_s: float = 0.0, end_s: float | None = None) -> list[float]:
    every = max(1, int(every))
    chosen = [b for b in beats if b >= start_s and (end_s is None or b <= end_s)]
    return chosen[::every]


def _envelope(samples: np.ndarray, rate: float) -> np.ndarray:
    # bins of exactly 1 ms whatever the rate (a whole-sample step gave 44.1 kHz an envelope at 1002.27 Hz, read
    # as 1000 Hz: 60 s came out 60.136 s, and two rates were compared on different time bases) (review 2026-10-29)
    frames = int(samples.size * ENVELOPE_RATE // rate)
    if frames < 1:
        return np.zeros(0)
    starts = np.ceil(np.arange(frames + 1) * rate / ENVELOPE_RATE - 1e-9).astype(np.int64)
    starts = np.minimum(starts, samples.size)
    magnitude = np.abs(samples[:starts[-1]].astype(np.float64))
    if not magnitude.size:
        return np.zeros(frames)
    counts = np.maximum(np.diff(starts), 1)
    energy = np.add.reduceat(magnitude, np.minimum(starts[:-1], magnitude.size - 1)) / counts
    # onsets matter more than loudness: the positive slope of the log energy
    slope = np.maximum(np.diff(np.log1p(1000.0 * energy), prepend=0.0), 0.0)
    slope -= slope.mean()
    norm = np.linalg.norm(slope)
    return slope / norm if norm > 0 else slope


def sync_offset(reference: np.ndarray, reference_rate: float, other: np.ndarray, other_rate: float,
                max_offset_s: float = 600.0) -> dict:
    """Seconds to DELAY `other` so its sound lines up with `reference` (negative: trim its start)."""
    a, b = _envelope(reference, reference_rate), _envelope(other, other_rate)
    if a.size < ENVELOPE_RATE or b.size < ENVELOPE_RATE:
        raise FilmError("each recording needs at least one second of sound")
    size = 1 << int(np.ceil(np.log2(a.size + b.size)))
    correlation = np.fft.irfft(np.fft.rfft(a, size) * np.conj(np.fft.rfft(b, size)), size)
    lags = np.concatenate([np.arange(0, size // 2), np.arange(-size // 2, 0)])
    window = np.abs(lags) <= max_offset_s * ENVELOPE_RATE
    scores = np.where(window, correlation, -np.inf)
    best = int(np.argmax(scores))
    peak = float(correlation[best])
    lag = int(lags[best])
    guard = int(0.05 * ENVELOPE_RATE)
    others = np.where(window & (np.abs(lags - lag) > guard), correlation, -np.inf)
    second = float(np.max(others)) if np.isfinite(np.max(others)) else 0.0
    confidence = 0.0 if peak <= 0 else float(np.clip(1.0 - max(second, 0.0) / peak, 0.0, 1.0))
    return {"offset_s": round(lag / ENVELOPE_RATE, 3), "correlation": round(peak, 4),
            "confidence": round(confidence, 3),
            "meaning": "delay the second recording by offset_s (negative: cut that much from its start) to line it "
                       "up with the reference",
            "method": "1 ms energy-onset envelopes cross-correlated (FFT)"}

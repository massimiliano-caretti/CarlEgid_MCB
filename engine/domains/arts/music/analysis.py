"""
Key, tempo, chords and sections of a song from its audio, in numpy (no extra library needed; for research-grade
results librosa / Essentia / madmom can be used by run_python when the user installed them).

  chroma    STFT (4096 / hop 2048 at about 22 kHz); the magnitude at the centre of each semitone C3..B6 (the nearest
            bin: summing every bin would favour the high octaves, which have more bins per semitone), folded onto
            the twelve pitch classes and log-compressed, one vector per frame
  key       the song's summed chroma correlated with the Krumhansl-Kessler major / minor profiles rotated to each
            tonic (engine/formats/midi/theory.py): the best three with their correlation
  tempo     spectral-flux onset envelope (hop 512), its autocorrelation over 60-200 BPM weighted by a log-normal
            preference around 120 BPM (half / double tempo are the usual ambiguity: both are reported)
  chords    the chroma averaged over windows of `beats_per_chord` beats matched with the 24 major / minor triad
            templates (cosine); quiet windows = "N" (no chord); equal neighbours merged
  sections  self-similarity of those windows, a checkerboard novelty curve, its peaks = boundaries; sections with
            similar chroma get the same letter (A, B, ...): an estimate of verse / chorus repetition
Every value is an estimate of a signal-processing method: the tools say so, and an ear can overrule it.
"""

from __future__ import annotations

import numpy as np

from engine.formats.midi.theory import KK_MAJOR, KK_MINOR
from engine.domains.arts.music import MusicError
from engine.domains.arts.music.harmony import key_label
from engine.formats.musician_files.chords import pc_name

CHROMA_FFT = 4096
CHROMA_HOP = 2048
ONSET_FFT = 1024
ONSET_HOP = 512
ANALYSIS_RATE = 22050
CHROMA_LOW, CHROMA_HIGH = 48, 95            # C3..B6: lower semitones are closer than the STFT resolution
MIN_BPM, MAX_BPM = 60.0, 200.0


def _stft_magnitude(samples: np.ndarray, size: int, hop: int) -> np.ndarray:
    if samples.size < size:
        samples = np.concatenate([samples, np.zeros(size - samples.size, dtype=samples.dtype)])
    frames = np.lib.stride_tricks.sliding_window_view(samples, size)[::hop]
    window = np.hanning(size).astype(np.float32)
    out = np.empty((len(frames), size // 2 + 1), dtype=np.float32)
    for first in range(0, len(frames), 1024):                      # bounded memory
        out[first:first + 1024] = np.abs(np.fft.rfft(frames[first:first + 1024] * window, axis=1))
    return out


def chroma(samples: np.ndarray, rate: float) -> tuple[np.ndarray, float, np.ndarray]:
    """(chroma frames x 12, seconds per frame, frame energy)."""
    magnitude = _stft_magnitude(samples, CHROMA_FFT, CHROMA_HOP)
    resolution = rate / CHROMA_FFT
    result = np.zeros((magnitude.shape[0], 12), dtype=np.float32)
    for midi in range(CHROMA_LOW, CHROMA_HIGH + 1):
        centre = 440.0 * 2 ** ((midi - 69) / 12)
        index = int(round(centre / resolution))
        if 0 < index < magnitude.shape[1]:
            result[:, midi % 12] += magnitude[:, index]
    energy = result.sum(axis=1)
    return np.log1p(10.0 * result / max(float(result.max()), 1e-9)), CHROMA_HOP / rate, energy


def keys(profile: np.ndarray, top: int = 3) -> list[dict]:
    weights = np.asarray(profile, dtype=float)
    if weights.sum() <= 0 or weights.std() == 0:
        raise MusicError("no tonal content found (silence, noise or drums only)")
    scores = []
    for minor, table in ((False, KK_MAJOR), (True, KK_MINOR)):
        for tonic in range(12):
            scores.append((float(np.corrcoef(weights, np.roll(np.asarray(table), tonic))[0, 1]), tonic, minor))
    scores.sort(reverse=True)
    return [{"key": key_label(tonic, minor), "correlation": round(score, 3)} for score, tonic, minor in scores[:top]]


def onset_envelope(samples: np.ndarray, rate: float) -> tuple[np.ndarray, float]:
    magnitude = np.log1p(100.0 * _stft_magnitude(samples, ONSET_FFT, ONSET_HOP))
    flux = np.maximum(np.diff(magnitude, axis=0), 0.0).sum(axis=1)
    width = max(1, int(round(0.5 * rate / ONSET_HOP)))             # remove a 0.5 s moving average
    trend = np.convolve(flux, np.ones(width) / width, mode="same")
    return np.maximum(flux - trend, 0.0), ONSET_HOP / rate


def tempo(envelope: np.ndarray, hop_s: float) -> dict:
    if envelope.size < 8 or not envelope.any():
        raise MusicError("no rhythm found (too short or no onsets)")
    centred = envelope - envelope.mean()
    size = 1 << int(np.ceil(np.log2(2 * centred.size)))
    spectrum = np.fft.rfft(centred, size)
    correlation = np.fft.irfft(spectrum * np.conj(spectrum), size)[:centred.size]
    lags = np.arange(correlation.size)
    with np.errstate(divide="ignore"):
        bpm = np.where(lags > 0, 60.0 / (lags * hop_s), 0.0)
    usable = (bpm >= MIN_BPM) & (bpm <= MAX_BPM)
    if not usable.any():
        raise MusicError("the recording is too short to measure a tempo")
    weight = np.exp(-0.5 * (np.log2(np.where(usable, bpm, 120.0) / 120.0) / 1.0) ** 2)
    score = np.where(usable, correlation * weight, -np.inf)
    lag = int(np.argmax(score))
    refined = float(lag)
    if 0 < lag < correlation.size - 1:
        a, b, c = correlation[lag - 1], correlation[lag], correlation[lag + 1]
        if a - 2 * b + c != 0:
            refined = lag + float(np.clip(0.5 * (a - c) / (a - 2 * b + c), -0.5, 0.5))
    value = 60.0 / (refined * hop_s)
    positive = correlation[usable]
    strength = float(correlation[lag] / positive.max()) if positive.max() > 0 else 0.0
    return {"bpm": round(value, 1), "alternatives": [round(value / 2, 1), round(value * 2, 1)],
            "confidence": round(max(0.0, min(1.0, strength)), 2)}


def _templates() -> tuple[np.ndarray, list[str]]:
    rows, names = [], []
    for minor in (False, True):
        for root in range(12):
            vector = np.zeros(12)
            vector[[root, (root + (3 if minor else 4)) % 12, (root + 7) % 12]] = 1.0
            rows.append(vector / np.linalg.norm(vector))
            names.append(pc_name(root, None, minor) + ("m" if minor else ""))
    return np.array(rows), names


def chords(frames: np.ndarray, frame_s: float, energy: np.ndarray, bpm: float, beats_per_chord: float = 2.0,
           max_listed: int = 200) -> tuple[list[dict], np.ndarray, float]:
    """(merged chord timeline, window chroma, window seconds)."""
    window_s = max(frame_s, 60.0 / max(bpm, 1.0) * beats_per_chord)
    per = max(1, int(round(window_s / frame_s)))
    count = frames.shape[0] // per
    if count == 0:
        raise MusicError("the recording is too short for a chord analysis")
    windows = frames[:count * per].reshape(count, per, 12).mean(axis=1)
    loudness = energy[:count * per].reshape(count, per).mean(axis=1)
    quiet = loudness < 0.1 * np.median(loudness[loudness > 0]) if (loudness > 0).any() else np.ones(count, bool)
    templates, names = _templates()
    norms = np.linalg.norm(windows, axis=1, keepdims=True)
    centred = windows - windows.mean(axis=1, keepdims=True)
    similarity = (np.clip(centred, 0, None) / np.maximum(norms, 1e-9)) @ templates.T
    labels = [("N" if quiet[i] else names[int(np.argmax(similarity[i]))]) for i in range(count)]
    timeline: list[dict] = []
    seconds = per * frame_s
    for index, label in enumerate(labels):
        if timeline and timeline[-1]["chord"] == label:
            timeline[-1]["end_s"] = round((index + 1) * seconds, 2)
        else:
            timeline.append({"start_s": round(index * seconds, 2), "end_s": round((index + 1) * seconds, 2),
                             "chord": label})
    return timeline[:max_listed], windows, seconds


def sections(windows: np.ndarray, window_s: float, kernel: int = 8, max_sections: int = 16) -> list[dict]:
    count = windows.shape[0]
    if count < 2 * kernel + 2:
        return []
    unit = windows / np.maximum(np.linalg.norm(windows, axis=1, keepdims=True), 1e-9)
    matrix = unit @ unit.T
    sign = np.ones((2 * kernel, 2 * kernel))
    sign[:kernel, kernel:] = sign[kernel:, :kernel] = -1
    novelty = np.zeros(count)
    for index in range(kernel, count - kernel):
        novelty[index] = float((matrix[index - kernel:index + kernel, index - kernel:index + kernel] * sign).sum())
    threshold = novelty.mean() + novelty.std()
    peaks = [i for i in range(1, count - 1) if novelty[i] > threshold and novelty[i] >= novelty[i - 1]
             and novelty[i] >= novelty[i + 1]]
    bounds, last = [0], 0
    for peak in peaks:
        if peak - last >= kernel:
            bounds.append(peak)
            last = peak
    bounds = bounds[:max_sections] + [count]
    means, letters, result = [], [], []
    for start, end in zip(bounds, bounds[1:]):
        mean = unit[start:end].mean(axis=0)
        mean = mean / max(np.linalg.norm(mean), 1e-9)
        letter = None
        for known, name in zip(means, letters):
            if float(mean @ known) > 0.97:
                letter = name
                break
        if letter is None:
            letter = chr(ord("A") + len(set(letters))) if len(set(letters)) < 26 else "?"
            means.append(mean)
            letters.append(letter)
        result.append({"section": letter, "start_s": round(start * window_s, 1), "end_s": round(end * window_s, 1)})
    return result


def analyse(samples: np.ndarray, rate: float, beats_per_chord: float = 2.0) -> dict:
    from engine.domains.arts.music.pitch import decimate

    samples, rate = decimate(np.asarray(samples, dtype=np.float32), rate, ANALYSIS_RATE)
    if samples.size < rate * 3:
        raise MusicError("the recording is too short (at least 3 seconds are needed)")
    frames, frame_s, energy = chroma(samples, rate)
    envelope, hop_s = onset_envelope(samples, rate)
    beat = tempo(envelope, hop_s)
    timeline, windows, window_s = chords(frames, frame_s, energy, beat["bpm"], beats_per_chord)
    totals: dict[str, float] = {}
    for item in timeline:
        totals[item["chord"]] = totals.get(item["chord"], 0.0) + item["end_s"] - item["start_s"]
    common = sorted(((c, round(s, 1)) for c, s in totals.items() if c != "N"), key=lambda pair: -pair[1])[:8]
    return {"duration_s": round(samples.size / rate, 2), "key": keys(frames.sum(axis=0)), "tempo": beat,
            "chords_by_time": [{"chord": c, "seconds": s} for c, s in common], "chord_timeline": timeline,
            "sections": sections(windows, window_s),
            "method": "CarlEgid numpy: chroma + Krumhansl-Kessler key, onset autocorrelation tempo, triad templates"}

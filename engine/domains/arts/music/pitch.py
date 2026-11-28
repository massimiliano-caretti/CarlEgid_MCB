"""
Fundamental frequency (f0) of a monophonic recording: a voice, a whistle, one instrument.

Two backends, chosen by music.pitch_backend:
  builtin   CarlEgid's YIN (de Cheveigné & Kawahara 2002) in numpy: the difference function computed with FFTs, the
            cumulative mean normalised difference, the first dip under the threshold refined to its local minimum,
            parabolic interpolation on the raw difference function; frames quieter than a fraction of the loud frames are unvoiced (relative, so
            the gain of the microphone does not matter)
  librosa   pYIN (Mauch & Dixon 2014) from librosa, when installed (auto = librosa when found, else builtin)
The result is one value per hop (10 ms): f0 in Hz (NaN = unvoiced) and a confidence 0..1.

Conversions: MIDI note 69 = A4 = music.reference_a4 Hz (440 by default); cents = 1200 * log2(f / f_ref).
"""

from __future__ import annotations

import importlib.util
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from engine.domains.arts.music import MusicError

HOP_S = 0.01
FMIN_HZ = 60.0                 # below a bass's E2 (82 Hz) with a margin
FMAX_HZ = 1400.0               # above a soprano's F6 (1397 Hz)
YIN_THRESHOLD = 0.15
SILENCE_RATIO = 0.06           # a frame whose RMS is under this fraction of the loud frames' RMS is unvoiced
TARGET_RATE = 16000            # recordings are decimated to about this rate (enough for f0 up to 1.4 kHz)
CHUNK_FRAMES = 512             # frames transformed at a time (bounded memory)


@dataclass
class PitchTrack:
    times: np.ndarray            # seconds, one per hop
    f0: np.ndarray               # Hz, NaN where unvoiced
    confidence: np.ndarray       # 0..1
    hop_s: float
    backend: str                 # "CarlEgid YIN" | "librosa pYIN"
    duration_s: float
    complete: bool = True        # False when only the first part of a long file was analysed

    @property
    def voiced(self) -> np.ndarray:
        return ~np.isnan(self.f0)

    def to_dict(self) -> dict:
        voiced = int(self.voiced.sum())
        return {"backend": self.backend, "duration_s": round(self.duration_s, 2), "frames": len(self.f0),
                "voiced_frames": voiced, "voiced_share": round(voiced / max(1, len(self.f0)), 3),
                "complete": self.complete}


# --------------------------------------------------------------------------- #
# Conversions
# --------------------------------------------------------------------------- #

def hz_to_midi(hz, a4: float = 440.0):
    return 69.0 + 12.0 * np.log2(np.asarray(hz, dtype=float) / float(a4))


def midi_to_hz(midi, a4: float = 440.0):
    return float(a4) * 2.0 ** ((np.asarray(midi, dtype=float) - 69.0) / 12.0)


def cents_between(hz, reference_hz):
    return 1200.0 * np.log2(np.asarray(hz, dtype=float) / np.asarray(reference_hz, dtype=float))


def nearest_note(hz: float, a4: float = 440.0) -> tuple[int, float]:
    """(nearest MIDI note, cents from it) of a frequency."""
    if not hz or hz <= 0 or not np.isfinite(hz):
        raise MusicError("no pitch")
    value = float(hz_to_midi(hz, a4))
    note = int(round(value))
    return note, round((value - note) * 100.0, 1)


# --------------------------------------------------------------------------- #
# Loading
# --------------------------------------------------------------------------- #

def load_audio(path: Path, ffmpeg: str | None, prefix: list[str] | None = None, max_seconds: float = 900.0,
               timeout_s: float = 300.0) -> tuple[np.ndarray, float, bool]:
    """(mono float32 samples, rate, complete) of an audio file (WAV / AIFF directly, the rest through ffmpeg)."""
    from engine.formats.audio import AudioError
    from engine.formats.audio.decode import decode

    try:
        signal = decode(Path(path), max_samples=int(max_seconds * 48000) + 1, max_seconds=max_seconds, ffmpeg=ffmpeg,
                        prefix=prefix, timeout_s=timeout_s, analysis_rate=TARGET_RATE)
    except AudioError as exc:
        raise MusicError(str(exc)) from exc
    return signal.samples, float(signal.rate), signal.complete


def decimate(samples: np.ndarray, rate: float, target: float = TARGET_RATE) -> tuple[np.ndarray, float]:
    """Lower the rate by an integer factor (block averages: a crude low-pass, enough for f0 analysis)."""
    factor = int(rate // target)
    if factor <= 1:
        return np.asarray(samples, dtype=np.float32), float(rate)
    usable = len(samples) - len(samples) % factor
    return samples[:usable].reshape(-1, factor).mean(axis=1).astype(np.float32), float(rate) / factor


# --------------------------------------------------------------------------- #
# YIN
# --------------------------------------------------------------------------- #

def _frames(samples: np.ndarray, length: int, hop: int) -> np.ndarray:
    padded = np.concatenate([samples, np.zeros(length, dtype=samples.dtype)])
    count = max(1, 1 + (len(samples) - 1) // hop)
    return np.lib.stride_tricks.sliding_window_view(padded, length)[::hop][:count]


def yin(samples: np.ndarray, rate: float, fmin: float = FMIN_HZ, fmax: float = FMAX_HZ, hop_s: float = HOP_S,
        threshold: float = YIN_THRESHOLD) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(times, f0 Hz with NaN = unvoiced, confidence) of a mono signal."""
    samples = np.asarray(samples, dtype=np.float64)
    if samples.size == 0:
        raise MusicError("the recording is empty")
    tau_min = max(2, int(rate / fmax))
    tau_max = int(np.ceil(rate / fmin))
    window = tau_max                                      # integration window: one period of the lowest pitch
    hop = max(1, int(round(hop_s * rate)))
    frames = _frames(samples, window + tau_max, hop)
    size = 1 << int(np.ceil(np.log2(2 * window + tau_max)))
    f0 = np.full(len(frames), np.nan)
    confidence = np.zeros(len(frames))
    rms = np.sqrt(np.mean(frames[:, :window] ** 2, axis=1))
    loud = np.percentile(rms, 95) if rms.size else 0.0
    gate = loud * SILENCE_RATIO
    for first in range(0, len(frames), CHUNK_FRAMES):
        block = frames[first:first + CHUNK_FRAMES]
        head = block[:, :window]
        # r(tau) = sum_j x[j] x[j + tau], j < window: cross-correlation of the head with the whole frame
        spectrum_full = np.fft.rfft(block, size, axis=1)
        spectrum_head = np.fft.rfft(head, size, axis=1)
        correlation = np.fft.irfft(np.conj(spectrum_head) * spectrum_full, size, axis=1)[:, :tau_max + 1]
        squares = np.cumsum(np.concatenate([np.zeros((len(block), 1)), block ** 2], axis=1), axis=1)
        energy_head = squares[:, window][:, None]
        taus = np.arange(tau_max + 1)
        energy_shift = squares[:, taus + window] - squares[:, taus]
        difference = np.maximum(energy_head + energy_shift - 2.0 * correlation, 0.0)
        cumulative = np.cumsum(difference[:, 1:], axis=1)
        normalised = np.ones_like(difference)
        normalised[:, 1:] = difference[:, 1:] * taus[1:] / np.maximum(cumulative, 1e-12)
        for row in range(len(block)):
            index = first + row
            if rms[index] <= gate or rms[index] <= 1e-6:
                continue
            curve = normalised[row]
            below = np.nonzero(curve[tau_min:tau_max] < threshold)[0]
            if below.size:
                tau = tau_min + int(below[0])
                while tau + 1 < tau_max and curve[tau + 1] < curve[tau]:
                    tau += 1
            else:
                tau = tau_min + int(np.argmin(curve[tau_min:tau_max]))
                if curve[tau] > 0.35:                     # no periodicity: noise or a breath
                    continue
            if 0 < tau < tau_max:                         # parabolic interpolation on the raw difference (less bias)
                a, b, c = difference[row, tau - 1], difference[row, tau], difference[row, tau + 1]
                shift = 0.5 * (a - c) / (a - 2 * b + c) if (a - 2 * b + c) != 0 else 0.0
                period = tau + float(np.clip(shift, -1.0, 1.0))
            else:
                period = float(tau)
            if period <= 0:
                continue
            f0[index] = rate / period
            confidence[index] = float(np.clip(1.0 - curve[tau], 0.0, 1.0))
    times = np.arange(len(frames)) * hop / rate
    return times, f0, confidence


# --------------------------------------------------------------------------- #
# Track of a file
# --------------------------------------------------------------------------- #

def librosa_available() -> bool:
    return importlib.util.find_spec("librosa") is not None


def choose_backend(setting: str = "auto") -> str:
    setting = str(setting or "auto").lower()
    if setting == "librosa" and not librosa_available():
        raise MusicError("music.pitch_backend is librosa but librosa is not installed")
    if setting == "librosa" or (setting == "auto" and librosa_available()):
        return "librosa"
    return "builtin"


def track_samples(samples: np.ndarray, rate: float, backend: str = "builtin", fmin: float = FMIN_HZ,
                  fmax: float = FMAX_HZ, complete: bool = True) -> PitchTrack:
    samples, rate = decimate(np.asarray(samples, dtype=np.float32), rate)
    duration = len(samples) / rate
    if backend == "librosa":
        import librosa

        hop = max(1, int(round(HOP_S * rate)))
        f0, voiced, probability = librosa.pyin(samples.astype(np.float32), fmin=fmin, fmax=fmax, sr=int(rate),
                                               frame_length=2048 if rate > 12000 else 1024, hop_length=hop)
        f0 = np.where(voiced, f0, np.nan)
        times = np.arange(len(f0)) * hop / rate
        return PitchTrack(times, f0, np.nan_to_num(probability), hop / rate, "librosa pYIN", duration, complete)
    times, f0, confidence = yin(samples, rate, fmin, fmax)
    # the real hop: a whole number of samples (220 at 22.05 kHz is 9.98 ms, not 10): note times use it
    hop_s = max(1, int(round(HOP_S * rate))) / rate
    return PitchTrack(times, f0, confidence, hop_s, "CarlEgid YIN", duration, complete)


def track_file(path: Path, ffmpeg: str | None, prefix: list[str] | None = None, backend: str = "auto",
               max_seconds: float = 900.0, fmin: float = FMIN_HZ, fmax: float = FMAX_HZ) -> PitchTrack:
    samples, rate, complete = load_audio(path, ffmpeg, prefix, max_seconds)
    return track_samples(samples, rate, choose_backend(backend), fmin, fmax, complete)

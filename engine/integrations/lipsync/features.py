"""
What the mouth can be read from in a voice's audio, RATE frames a second (pure numpy, a few ms a sentence):

  energy     loudness in dB, scaled 0 (45 dB under the loud end, the 95th percentile) .. 1
  level      RMS scaled to its loud end, 0..1 (the one channel the interface sent until now: kept as is)
  voiced     share of the spectrum under 1.1 kHz (the voice's own band: vowels, nasals, approximants)
  high       share above 2.6 kHz (the noise of fricatives: s, ʃ, f; a plosive's burst)
  nasal      share under 350 Hz against the 350..1100 Hz band (the murmur of m and n: energy at the bottom only)
  zcr        zero crossings a sample (noise crosses zero often, a vowel seldom)
  f1, f2     the first two formants (Hz), peaks of the LPC envelope (Markel & Gray 1976; Rabiner & Schafer 1978:
             autocorrelation LPC, Levinson-Durbin) on audio brought to ~11 kHz: F1 rises as the jaw opens, F2 is high
             for spread front vowels and low for rounded back ones (Peterson & Barney 1952; Fant 1960)

  read_wav(bytes) -> (samples float32 -1..1 mono, sample rate)
  frames(samples, sample_rate, rate) -> dict of 1-D arrays, one value a frame
"""

from __future__ import annotations

import io
import wave

import numpy as np

WINDOW_S = 0.025                    # analysis window (the usual 25 ms of speech analysis)
LPC_RATE = 11025                    # the formants are read at about this rate (F2 under 3 kHz)
LPC_ORDER = 12                      # 2 + rate / 1000: about five formants
FLOOR_DB = 45.0                     # quieter than the loud end by this much: energy 0
LOUD_END = 95                       # the percentile taken as the loud end (one peak never sets the scale)


def read_wav(data: bytes) -> tuple[np.ndarray, int]:
    with wave.open(io.BytesIO(data)) as source:
        width, channels, rate = source.getsampwidth(), source.getnchannels(), source.getframerate()
        raw = source.readframes(source.getnframes())
    if width == 2:
        samples = np.frombuffer(raw, "<i2").astype(np.float32) / 32768.0
    elif width == 4:
        samples = np.frombuffer(raw, "<i4").astype(np.float32) / 2147483648.0
    elif width == 1:
        samples = (np.frombuffer(raw, np.uint8).astype(np.float32) - 128.0) / 128.0
    else:
        raise ValueError(f"unsupported sample width {width}")
    if channels > 1:
        samples = samples[: len(samples) // channels * channels].reshape(-1, channels).mean(axis=1)
    return samples, rate


def _framed(samples: np.ndarray, hop: int, size: int) -> np.ndarray:
    """(frames, size) windows centred on k * hop (zero padded at the ends)."""
    count = int(np.ceil(len(samples) / hop))
    padded = np.concatenate([np.zeros(size // 2, np.float32), samples, np.zeros(size + hop, np.float32)])
    index = np.arange(count)[:, None] * hop + np.arange(size)[None, :]
    return padded[index]


def _decimate(samples: np.ndarray, factor: int) -> np.ndarray:
    if factor <= 1:
        return samples
    taps = 8 * factor + 1                                     # windowed-sinc low-pass at the new Nyquist
    n = np.arange(taps) - taps // 2
    kernel = np.sinc(n / factor) * np.hamming(taps)
    kernel /= kernel.sum()
    return np.convolve(samples, kernel, mode="same")[::factor].astype(np.float32)


def _lpc(windows: np.ndarray, order: int) -> np.ndarray:
    """(frames, order + 1) prediction polynomials, Levinson-Durbin vectorised over the frames."""
    count, size = windows.shape
    spectrum = np.fft.rfft(windows, n=2 * size, axis=1)
    autocorr = np.fft.irfft(np.abs(spectrum) ** 2, axis=1)[:, : order + 1]
    autocorr[:, 0] *= 1.0 + 1e-6                              # white-noise correction: always solvable
    autocorr[:, 0] += 1e-12
    a = np.zeros((count, order + 1))
    a[:, 0] = 1.0
    error = autocorr[:, 0].copy()
    for i in range(1, order + 1):
        k = -(a[:, :i] * autocorr[:, i:0:-1]).sum(axis=1) / error
        a[:, 1:i + 1] = a[:, 1:i + 1] + k[:, None] * a[:, i - 1::-1][:, :i]
        error *= 1.0 - k * k
        error = np.maximum(error, 1e-12)
    return a


def _formants(samples: np.ndarray, rate: int, hop_s: float, count: int) -> tuple[np.ndarray, np.ndarray]:
    factor = max(1, int(round(rate / LPC_RATE)))
    low = _decimate(samples, factor)
    low_rate = rate / factor
    low = np.append(low[0], low[1:] - 0.63 * low[:-1])        # pre-emphasis (the glottal tilt)
    hop = hop_s * low_rate
    size = int(round(WINDOW_S * low_rate))
    index = np.round(np.arange(count) * hop).astype(int)[:, None] + np.arange(size)[None, :]
    padded = np.concatenate([np.zeros(size // 2), low, np.zeros(size + int(hop) + 2)])
    windows = padded[index] * np.hamming(size)[None, :]
    a = _lpc(windows, LPC_ORDER)
    grid = 512
    envelope = -np.log(np.abs(np.fft.rfft(a, n=2 * grid, axis=1)) + 1e-9)    # 1 / |A|: the vocal tract's peaks
    hertz = np.arange(grid + 1) * low_rate / (2 * grid)
    peaks = (envelope[:, 1:-1] > envelope[:, :-2]) & (envelope[:, 1:-1] >= envelope[:, 2:])
    peaks = np.pad(peaks, ((0, 0), (1, 1)))
    f1 = _first_peak(envelope, peaks, hertz, 220.0, 1050.0)
    f2 = _first_peak(envelope, peaks, hertz, np.maximum(f1 + 250.0, 700.0), 2900.0)
    return f1, f2


def _first_peak(envelope: np.ndarray, peaks: np.ndarray, hertz: np.ndarray, low, high: float) -> np.ndarray:
    """The strongest envelope peak between low and high Hz in each frame (the band's middle when none)."""
    low = np.broadcast_to(np.asarray(low, float), (len(envelope),))
    inside = (hertz[None, :] >= low[:, None]) & (hertz[None, :] <= high)
    score = np.where(peaks & inside, envelope, -np.inf)
    best = score.argmax(axis=1)
    found = np.isfinite(score[np.arange(len(score)), best])
    return np.where(found, hertz[best], (low + high) / 2)


def frames(samples: np.ndarray, rate: int, frame_rate: int) -> dict[str, np.ndarray]:
    hop = rate / frame_rate
    count = max(1, int(np.ceil(len(samples) / hop)))
    size = int(round(WINDOW_S * rate))
    step = max(1, int(round(hop)))
    windows = _framed(samples.astype(np.float32), step, size)[:count]
    rms = np.sqrt((windows ** 2).mean(axis=1))
    # the level exactly as companion_photo.js levels() computed it (RMS over the hop, no window): kept for the old path
    plain = _framed(samples.astype(np.float32), step, step)[:count]
    level = np.sqrt((plain ** 2).mean(axis=1))
    spectrum = np.abs(np.fft.rfft(windows * np.hanning(size)[None, :], axis=1)) ** 2
    hertz = np.fft.rfftfreq(size, 1.0 / rate)
    total = spectrum.sum(axis=1) + 1e-12

    def band(low: float, high: float) -> np.ndarray:
        return spectrum[:, (hertz >= low) & (hertz < high)].sum(axis=1)

    bottom, first = band(60, 350), band(350, 1100)
    db = 20 * np.log10(rms + 1e-9)
    loud = np.percentile(db, LOUD_END) if len(db) else 0.0
    crossings = np.abs(np.diff(np.signbit(windows).astype(np.int8), axis=1)).mean(axis=1)
    f1, f2 = _formants(samples, rate, 1.0 / frame_rate, count)
    top = np.percentile(level, LOUD_END) if len(level) else 0.0
    return {
        "energy": np.clip((db - (loud - FLOOR_DB)) / FLOOR_DB, 0.0, 1.0),
        "level": np.clip(level / top, 0.0, 1.0) if top > 0 else np.zeros(count),
        "voiced": (bottom + first) / total,
        "high": band(2600, rate / 2) / total,
        "nasal": bottom / (bottom + first + 1e-12),
        "zcr": crossings,
        "f1": f1, "f2": f2,
    }


__all__ = ["frames", "read_wav"]

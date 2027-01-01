"""
Pictures of a sound (numpy + Pillow): a waveform and a spectrogram PNG.

waveform: per pixel column the minimum / maximum of the samples (the outline) and the RMS (the inner band), a time
axis with round ticks, the peak and RMS level in dBFS in the caption.
spectrogram: a short-time Fourier transform (Hann window, 2048 / 1024 points, a hop chosen so there is about one
frame per pixel column, frames computed in batches to bound memory), magnitudes in dB relative to the loudest bin
(down to dynamic_db), a perceptual "inferno"-like colour map, a linear frequency axis in kHz and the time axis.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from engine.formats.audio import AudioError

MARGIN_LEFT, MARGIN_RIGHT, MARGIN_TOP, MARGIN_BOTTOM = 56, 16, 28, 30
BACKGROUND, AXIS, TEXT = (255, 255, 255), (120, 120, 120), (40, 40, 40)
WAVE_OUTLINE, WAVE_RMS = (66, 133, 244), (25, 72, 160)
INFERNO = ((0, 0, 4), (31, 12, 72), (85, 15, 109), (136, 34, 106), (186, 54, 85), (227, 89, 51), (249, 140, 10),
           (249, 201, 50), (252, 255, 164))
MAX_FRAMES_PER_BATCH = 2048


def _font():
    from PIL import ImageFont

    try:
        return ImageFont.load_default(size=11)
    except TypeError:                                # Pillow < 10.1: one size only
        return ImageFont.load_default()


def nice_step(span: float, ticks: int = 8) -> float:
    """A round tick step (1, 2, 5 x 10^n) giving about `ticks` ticks over span."""
    if span <= 0:
        return 1.0
    raw = span / ticks
    power = 10 ** math.floor(math.log10(raw))
    for factor in (1, 2, 5, 10):
        if raw <= factor * power:
            return factor * power
    return 10 * power


def time_label(seconds: float, step: float) -> str:
    if step < 1:
        return f"{seconds:.1f}s" if step >= 0.1 else f"{seconds:.2f}s"
    if seconds >= 3600:
        return f"{int(seconds // 3600)}:{int(seconds % 3600 // 60):02d}:{int(seconds % 60):02d}"
    if seconds >= 60:
        return f"{int(seconds // 60)}:{int(seconds % 60):02d}"
    return f"{int(seconds)}s"


def _time_axis(draw, width: int, height: int, duration: float, font) -> None:
    left, right, bottom = MARGIN_LEFT, width - MARGIN_RIGHT, height - MARGIN_BOTTOM
    draw.line([(left, bottom), (right, bottom)], fill=AXIS)
    step = nice_step(duration)
    tick = 0.0
    while tick <= duration + 1e-9 and step > 0:
        x = left + (right - left) * (tick / duration if duration else 0)
        draw.line([(x, bottom), (x, bottom + 4)], fill=AXIS)
        draw.text((x, bottom + 6), time_label(tick, step), fill=TEXT, font=font, anchor="ma")
        tick += step


def dbfs(value: float) -> str:
    return "-inf dBFS" if value <= 1e-9 else f"{20 * math.log10(value):.1f} dBFS"


def waveform(samples: np.ndarray, rate: float, target: Path, width: int = 1200, height: int = 300,
             title: str = "") -> dict:
    """Draws the waveform PNG; returns {peak, rms} (linear, 0..1)."""
    from PIL import Image, ImageDraw

    if samples.size == 0:
        raise AudioError("no samples to draw")
    width, height = max(300, int(width)), max(120, int(height))
    image = Image.new("RGB", (width, height), BACKGROUND)
    draw = ImageDraw.Draw(image)
    font = _font()
    left, right = MARGIN_LEFT, width - MARGIN_RIGHT
    top, bottom = MARGIN_TOP, height - MARGIN_BOTTOM
    columns = right - left
    middle = (top + bottom) / 2
    half = (bottom - top) / 2
    edges = np.linspace(0, samples.size, columns + 1).astype(np.int64)
    peak = float(np.max(np.abs(samples)))
    rms_total = float(np.sqrt(np.mean(np.square(samples, dtype=np.float64))))
    for column in range(columns):
        piece = samples[edges[column]:max(edges[column + 1], edges[column] + 1)]
        low, high = float(piece.min()), float(piece.max())
        rms = float(np.sqrt(np.mean(np.square(piece, dtype=np.float64))))
        x = left + column
        draw.line([(x, middle - high * half), (x, middle - low * half)], fill=WAVE_OUTLINE)
        if rms > 0:
            draw.line([(x, middle - rms * half), (x, middle + rms * half)], fill=WAVE_RMS)
    draw.line([(left, middle), (right, middle)], fill=(200, 200, 200))
    for level, label in ((1.0, "0 dB"), (0.5, "-6 dB")):
        for sign in (1, -1):
            y = middle - sign * level * half
            draw.line([(left - 4, y), (left, y)], fill=AXIS)
        draw.text((left - 6, middle - level * half), label, fill=TEXT, font=font, anchor="rm")
    duration = samples.size / rate if rate else 0.0
    _time_axis(draw, width, height, duration, font)
    caption = f"{title}  peak {dbfs(peak)}, RMS {dbfs(rms_total)}" if title else \
        f"peak {dbfs(peak)}, RMS {dbfs(rms_total)}"
    draw.text((left, 8), caption, fill=TEXT, font=font)
    image.save(target, "PNG", optimize=True)
    return {"peak": peak, "rms": rms_total}


def _colour_map(values: np.ndarray) -> np.ndarray:
    """values 0..1 -> RGB uint8 through the INFERNO anchors."""
    anchors = np.asarray(INFERNO, dtype=np.float32)
    position = np.clip(values, 0, 1) * (len(anchors) - 1)
    low = np.floor(position).astype(np.int32)
    high = np.minimum(low + 1, len(anchors) - 1)
    fraction = (position - low)[..., None]
    return (anchors[low] * (1 - fraction) + anchors[high] * fraction).astype(np.uint8)


def stft_db(samples: np.ndarray, rate: float, columns: int, n_fft: int | None = None) -> tuple[np.ndarray, int]:
    """(dB magnitudes [frequency bins x frames], n_fft), relative to the loudest bin."""
    n_fft = n_fft or (2048 if rate > 16000 else 1024)
    if samples.size < n_fft:
        samples = np.pad(samples, (0, n_fft - samples.size))
    hop = max(n_fft // 8, (samples.size - n_fft) // max(columns, 1) or 1)
    count = 1 + (samples.size - n_fft) // hop
    window = np.hanning(n_fft).astype(np.float32)
    frames = []
    for first in range(0, count, MAX_FRAMES_PER_BATCH):
        starts = np.arange(first, min(count, first + MAX_FRAMES_PER_BATCH)) * hop
        batch = samples[starts[:, None] + np.arange(n_fft)[None, :]] * window
        frames.append(np.abs(np.fft.rfft(batch, axis=1)).astype(np.float32))
    magnitudes = np.concatenate(frames, axis=0).T
    reference = float(magnitudes.max()) or 1.0
    return 20 * np.log10(np.maximum(magnitudes / reference, 1e-12)), n_fft


def spectrogram(samples: np.ndarray, rate: float, target: Path, width: int = 1200, height: int = 420,
                title: str = "", dynamic_db: float = 90.0) -> dict:
    """Draws the spectrogram PNG; returns {n_fft, max_hz, dominant_hz}."""
    from PIL import Image, ImageDraw

    if samples.size == 0 or not rate:
        raise AudioError("no samples to draw")
    width, height = max(300, int(width)), max(160, int(height))
    left, right = MARGIN_LEFT, width - MARGIN_RIGHT
    top, bottom = MARGIN_TOP, height - MARGIN_BOTTOM
    columns, rows = right - left, bottom - top
    decibels, n_fft = stft_db(samples, rate, columns)
    levels = (decibels + dynamic_db) / dynamic_db
    rgb = _colour_map(levels[::-1])                                     # low frequencies at the bottom
    picture = Image.fromarray(rgb, "RGB").resize((columns, rows), Image.Resampling.BILINEAR)
    image = Image.new("RGB", (width, height), BACKGROUND)
    image.paste(picture, (left, top))
    draw = ImageDraw.Draw(image)
    font = _font()
    nyquist = rate / 2
    step = nice_step(nyquist / 1000, 6) * 1000
    frequency = 0.0
    while frequency <= nyquist + 1e-6:
        y = bottom - rows * frequency / nyquist
        draw.line([(left - 4, y), (left, y)], fill=AXIS)
        label = f"{frequency / 1000:g}k" if frequency else "0"
        draw.text((left - 6, y), label, fill=TEXT, font=font, anchor="rm")
        frequency += step
    draw.text((4, top - 18), "Hz", fill=TEXT, font=font)
    _time_axis(draw, width, height, samples.size / rate, font)
    spectrum = np.mean(np.power(10.0, decibels / 20.0), axis=1)
    dominant = float(np.argmax(spectrum[1:]) + 1) * rate / n_fft if spectrum.size > 1 else 0.0
    caption = f"{title}  " if title else ""
    draw.text((left, 8), f"{caption}spectrogram, {n_fft}-point FFT, 0 to {nyquist / 1000:.1f} kHz, "
                         f"{dynamic_db:.0f} dB range", fill=TEXT, font=font)
    image.save(target, "PNG", optimize=True)
    return {"n_fft": n_fft, "max_hz": nyquist, "dominant_hz": dominant}

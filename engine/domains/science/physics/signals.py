"""
The user's recordings, pictures and project files for the Physics agent, read in CarlEgid's process (numpy, Pillow
and the standard library; the video tracker and the binary formats of the field run in the agent's Python, see
engine/sandbox/helpers/physics_engine.py):

  audio        WAV, or any audio / video file FFmpeg reads (decoded in the sandbox first): dominant frequencies
               (Hann-windowed FFT, parabolic peak interpolation; the check is a zero-crossing estimate of the
               strongest tone), beats (frequency of the envelope), echo delay
  fringes      a photographed interference / diffraction pattern: the intensity profile across the fringes, their
               period in pixels (FFT, checked by the mean distance of the maxima), and in metres with a scale; with
               the wavelength and the screen distance, the slit spacing d = lambda L / spacing
  measure      distances on a photo from pixel coordinates and one reference of known length
  digitize     a photographed / scanned plot (WebPlotDigitizer-like): two calibration points per axis (linear or
               log), then the pixel points given, or the pixels of one curve colour -> data. The values must be
               SHOWN to the user and confirmed before use
  tracker      Tracker (.trk, Open Source Physics) projects: the point masses and their positions per frame

Nothing is written here; charts and CSV tables are made by the tools into the chat's outputs folder.
"""

from __future__ import annotations

import math
import wave
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Sequence

import numpy as np

MAX_AUDIO_SECONDS = 600
MAX_IMAGE_PIXELS = 50_000_000


class SignalError(ValueError):
    """A file that cannot be measured as asked (the message says why)."""


# --------------------------------------------------------------------------- #
# Audio
# --------------------------------------------------------------------------- #

DECODE_TIMEOUT_S = 120


def _decoded_wav(path: Path, start_s: float, duration_s: float | None, work: Path) -> Path | None:
    """`path` (mp3, m4a, mp4, ogg, flac...) decoded by FFmpeg into a 16-bit mono WAV in `work`, only the asked span
    (at most MAX_AUDIO_SECONDS): in the sandbox (no network, writes only in `work`); None without FFmpeg."""
    from engine.core.platform import os_support
    from engine.formats.common.programs import ConversionFailed, run_program
    from engine.formats.common.safety import UnsafeDocument

    program = os_support.find_program("ffmpeg")
    if not program:
        return None
    span = MAX_AUDIO_SECONDS if duration_s is None else min(float(duration_s), MAX_AUDIO_SECONDS)
    output = work / "decoded.wav"
    try:
        run_program([program, "-nostdin", "-y", "-loglevel", "error", "-ss", f"{max(0.0, float(start_s)):.3f}",
                     "-i", str(path.resolve()), "-t", f"{max(0.0, span):.3f}", "-vn", "-ac", "1",
                     "-c:a", "pcm_s16le", str(output)], work, timeout_s=DECODE_TIMEOUT_S, readable=[path])
    except (ConversionFailed, UnsafeDocument, OSError) as exc:
        first = str(exc).strip().splitlines()[-1][:200] if str(exc).strip() else type(exc).__name__
        raise SignalError(f"{path.name}: not a PCM WAV file, and FFmpeg could not read it as audio ({first})") from None
    return output if output.is_file() and output.stat().st_size else None


def read_wav(path: Path, start_s: float = 0.0, duration_s: float | None = None) -> tuple[np.ndarray, int]:
    """Mono float samples in [-1, 1] and the sample rate of a PCM WAV file (8 / 16 / 24 / 32 bit); any other audio
    or video file (mp3, m4a, mp4, ogg, flac...) is decoded by FFmpeg first when it is installed."""
    try:
        return _read_pcm_wav(path, start_s, duration_s)
    except SignalError as exc:
        if "not a PCM WAV file" not in str(exc):
            raise
        import tempfile

        with tempfile.TemporaryDirectory(prefix="carlegid_signal_") as folder:
            decoded = _decoded_wav(path, start_s, duration_s, Path(folder))
            if decoded is None:
                raise SignalError(f"{path.name}: not a PCM WAV file, and FFmpeg (which would read it) is not "
                                  "installed; convert it first (e.g. ffmpeg -i in.m4a out.wav)") from None
            return _read_pcm_wav(decoded)


def _read_pcm_wav(path: Path, start_s: float = 0.0, duration_s: float | None = None) -> tuple[np.ndarray, int]:
    """Mono float samples in [-1, 1] and the sample rate of a PCM WAV file (8 / 16 / 24 / 32 bit)."""
    try:
        with wave.open(str(path), "rb") as handle:
            rate, channels, width, frames = (handle.getframerate(), handle.getnchannels(), handle.getsampwidth(),
                                             handle.getnframes())
            first = int(max(0.0, float(start_s)) * rate)
            count = frames - first if duration_s is None else int(float(duration_s) * rate)
            count = max(0, min(count, frames - first, MAX_AUDIO_SECONDS * rate))
            handle.setpos(min(first, frames))
            raw = handle.readframes(count)
    except (wave.Error, EOFError) as exc:
        raise SignalError(f"{path.name}: not a PCM WAV file ({exc}); convert it first (e.g. ffmpeg -i in.m4a "
                          "out.wav)") from None
    if width == 3:
        bytes_ = np.frombuffer(raw, np.uint8).reshape(-1, 3)
        data = (bytes_[:, 0].astype(np.int32) | (bytes_[:, 1].astype(np.int32) << 8)
                | (bytes_[:, 2].astype(np.int32) << 16))
        data = np.where(data >= 1 << 23, data - (1 << 24), data) / float(1 << 23)
    elif width in (1, 2, 4):
        dtype = {1: np.uint8, 2: np.int16, 4: np.int32}[width]
        data = np.frombuffer(raw, dtype).astype(float)
        data = (data - 128) / 128 if width == 1 else data / float(2 ** (8 * width - 1))
    else:
        raise SignalError(f"{width * 8}-bit samples are not supported")
    if channels > 1:
        data = data.reshape(-1, channels).mean(axis=1)
    if data.size < 64:
        raise SignalError("the recording is too short")
    return data, rate


def _peaks(spectrum: np.ndarray, count: int, min_ratio: float = 0.05) -> list[int]:
    found = []
    top = float(spectrum.max()) or 1.0
    candidates = np.where((spectrum[1:-1] > spectrum[:-2]) & (spectrum[1:-1] >= spectrum[2:]))[0] + 1
    for index in candidates[np.argsort(spectrum[candidates])[::-1]]:
        if spectrum[index] < min_ratio * top:
            break
        if all(abs(index - other) > 3 for other in found):
            found.append(int(index))
        if len(found) >= count:
            break
    return found


def audio(path: Path, start_s: float = 0.0, duration_s: float | None = None, peaks: int = 6,
          min_frequency_Hz: float = 20.0) -> dict:
    """Frequencies, beats and echo delay of a WAV recording."""
    samples, rate = read_wav(path, start_s, duration_s)
    samples = samples - samples.mean()
    n = samples.size
    window = np.hanning(n)
    spectrum = np.abs(np.fft.rfft(samples * window))
    freqs = np.fft.rfftfreq(n, 1 / rate)
    spectrum[freqs < float(min_frequency_Hz)] = 0
    rows = []
    for k in _peaks(spectrum, int(peaks)):
        if 0 < k < spectrum.size - 1:
            a, b, c = np.log(spectrum[k - 1:k + 2] + 1e-300)
            shift = 0.5 * (a - c) / (a - 2 * b + c) if (a - 2 * b + c) else 0.0
        else:
            shift = 0.0
        rows.append({"frequency_Hz": float((k + shift) * rate / n), "relative_amplitude": float(spectrum[k] /
                                                                                                spectrum.max())})
    resolution = rate / n
    data = {"file": path.name, "sample_rate_Hz": rate, "duration_s": n / rate, "resolution_Hz": resolution,
            "peaks": rows, "rms": float(np.sqrt(np.mean(samples ** 2)))}
    # beats: the slow modulation of the envelope
    envelope = np.abs(samples)
    block = max(1, rate // 200)                                      # 200 Hz envelope sampling
    env = envelope[: envelope.size // block * block].reshape(-1, block).mean(axis=1)
    if env.size > 32:
        env_spec = np.abs(np.fft.rfft((env - env.mean()) * np.hanning(env.size)))
        env_freqs = np.fft.rfftfreq(env.size, block / rate)
        valid = (env_freqs > 0.3) & (env_freqs < 30)
        if valid.any() and env_spec[valid].max() > 0:
            k = int(np.argmax(np.where(valid, env_spec, 0)))
            data["envelope_modulation_Hz"] = float(env_freqs[k])
        if len(rows) >= 2:
            data["difference_of_two_strongest_Hz"] = abs(rows[0]["frequency_Hz"] - rows[1]["frequency_Hz"])
        # echo: the strongest envelope autocorrelation peak after the first 20 ms
        centred = env - env.mean()
        # autocorrelation through the FFT (zero-padded: linear, not circular): np.correlate is O(n^2), minutes for
        # a 10-minute recording
        size = 1 << int(2 * centred.size - 1).bit_length()
        spectrum_env = np.fft.rfft(centred, size)
        corr = np.fft.irfft(spectrum_env * np.conj(spectrum_env), size)[:centred.size]
        lag0 = int(0.02 * 200)
        if corr.size > lag0 + 2 and corr[0] > 0:
            lag = lag0 + int(np.argmax(corr[lag0:]))
            data["envelope_repeat_s"] = lag * block / rate
            data["envelope_repeat_strength"] = float(corr[lag] / corr[0])
    if rows:
        # check: zero crossings of the signal band-passed around the strongest peak
        f0 = rows[0]["frequency_Hz"]
        mask = np.abs(freqs - f0) < max(5 * resolution, 0.05 * f0)
        band = np.fft.irfft(np.fft.rfft(samples) * mask, n)
        crossings = np.where(np.diff(np.signbit(band)))[0]
        if crossings.size > 4:
            estimate = (crossings.size - 1) / 2 / ((crossings[-1] - crossings[0]) / rate)
            data["check"] = {"zero_crossing_frequency_Hz": float(estimate),
                             "agrees": bool(abs(estimate - f0) <= max(2 * resolution, 0.01 * f0))}
    data["notes"] = ["the uncertainty of a frequency is about the resolution / 10 for a clean tone; record longer "
                     "for a finer resolution", "a phone microphone filters below ~100 Hz and above ~15 kHz"]
    return data


# --------------------------------------------------------------------------- #
# Pictures
# --------------------------------------------------------------------------- #

def _grey(path: Path) -> np.ndarray:
    from PIL import Image

    with Image.open(path) as image:
        if image.width * image.height > MAX_IMAGE_PIXELS:
            raise SignalError("the picture is too large")
        return np.asarray(image.convert("L"), dtype=float)


def fringes(path: Path, direction: str = "horizontal", band: Sequence[int] | None = None,
            metres_per_pixel: float | None = None, wavelength_nm: float | None = None,
            screen_m: float | None = None) -> dict:
    """
    Period of the fringes of a pattern photographed face on. direction: the direction ACROSS the fringes
    ("horizontal" = fringes are vertical lines). band: [first, last] rows (or columns) averaged; default the middle
    fifth.
    """
    grey = _grey(path)
    image = grey if direction == "horizontal" else grey.T
    rows = image.shape[0]
    first, last = (int(band[0]), int(band[1])) if band else (int(rows * 0.4), int(rows * 0.6) + 1)
    if not 0 <= first < last <= rows:
        raise SignalError(f"band must be within 0..{rows}")
    profile = image[first:last].mean(axis=0)
    detrended = profile - np.convolve(profile, np.ones(51) / 51, mode="same") if profile.size > 120 else \
        profile - profile.mean()
    spectrum = np.abs(np.fft.rfft(detrended * np.hanning(detrended.size)))
    freqs = np.fft.rfftfreq(detrended.size)
    valid = (freqs > 2 / detrended.size) & (freqs < 0.45)
    if not valid.any() or spectrum[valid].max() <= 0:
        raise SignalError("no periodic fringes found across that direction")
    k = int(np.argmax(np.where(valid, spectrum, 0)))
    shift = 0.0
    if 0 < k < spectrum.size - 1:                                    # parabolic interpolation of the peak
        a, b, c = np.log(spectrum[k - 1:k + 2] + 1e-300)
        shift = 0.5 * (a - c) / (a - 2 * b + c) if (a - 2 * b + c) else 0.0
    period = detrended.size / (k + shift)
    smooth = np.convolve(profile, np.ones(max(1, int(period / 6))) / max(1, int(period / 6)), mode="same")
    maxima = [i for i in range(1, smooth.size - 1) if smooth[i] >= smooth[i - 1] and smooth[i] > smooth[i + 1]]
    kept: list[int] = []
    for i in sorted(maxima, key=lambda j: -smooth[j]):
        if all(abs(i - j) > 0.6 * period for j in kept):
            kept.append(i)
    kept.sort()
    data = {"file": path.name, "profile_length_px": int(profile.size), "band": [first, last],
            "period_px": period, "maxima_px": kept[:60], "fringes_counted": len(kept),
            "contrast": float((profile.max() - profile.min()) / (profile.max() + profile.min() + 1e-12))}
    if len(kept) >= 3:
        mean_gap = float(np.mean(np.diff(kept)))
        data["check"] = {"mean_distance_of_maxima_px": mean_gap,
                         "agrees": bool(abs(mean_gap - period) <= 0.1 * period)}
    if metres_per_pixel:
        spacing = period * float(metres_per_pixel)
        data["period_m"] = spacing
        if wavelength_nm and screen_m:
            data["slit_spacing_m"] = float(wavelength_nm) * 1e-9 * float(screen_m) / spacing
            data["formula"] = "d = lambda L / fringe spacing (small angles)"
    else:
        data["note"] = "give metres_per_pixel (a ruler in the photo: measure) to get the spacing in metres"
    return data


def measure(points_px: Sequence[Sequence[float]], reference_px: Sequence[Sequence[float]],
            reference_length: float, unit: str = "m") -> dict:
    """Distances between consecutive points, scaled by a reference segment of known length in the same picture."""
    (x1, y1), (x2, y2) = [tuple(map(float, p)) for p in reference_px[:2]]
    ref = math.hypot(x2 - x1, y2 - y1)
    if ref <= 0:
        raise SignalError("the reference points coincide")
    scale = float(reference_length) / ref
    pts = [tuple(map(float, p)) for p in points_px]
    if len(pts) < 2:
        raise SignalError("give at least two points")
    segments = [math.hypot(b[0] - a[0], b[1] - a[1]) * scale for a, b in zip(pts, pts[1:])]
    return {"scale_per_px": scale, "unit": unit, "segments": segments, "total": sum(segments),
            "notes": ["valid only in the plane of the reference, photographed face on (perspective and lens "
                      "distortion add errors: say so)",
                      "uncertainty: about 1-2 px at each end, i.e. about " + f"{2 * scale:.3g} {unit}"]}


def digitize(path: Path, x_calibration: Sequence[Sequence[float]], y_calibration: Sequence[Sequence[float]],
             points_px: Sequence[Sequence[float]] | None = None, colour: Sequence[int] | None = None,
             tolerance: int = 40, x_log: bool = False, y_log: bool = False, samples: int = 100) -> dict:
    """
    x_calibration: [[pixel_x, value], [pixel_x, value]]; y_calibration: [[pixel_y, value], [pixel_y, value]]. Then
    either points_px (the pixels of markers read on the picture) or colour [r, g, b] of one curve (the median pixel
    row of that colour in each column).
    """
    def axis(calibration, log):
        (p1, v1), (p2, v2) = [tuple(map(float, c)) for c in calibration[:2]]
        if p1 == p2:
            raise SignalError("the two calibration pixels of an axis must differ")
        if log and (v1 <= 0 or v2 <= 0):
            raise SignalError("a log axis needs positive calibration values")
        f1, f2 = (math.log10(v1), math.log10(v2)) if log else (v1, v2)

        def convert(p):
            value = f1 + (np.asarray(p, float) - p1) * (f2 - f1) / (p2 - p1)
            return 10 ** value if log else value
        return convert

    to_x, to_y = axis(x_calibration, x_log), axis(y_calibration, y_log)
    if points_px:
        pts = np.asarray(points_px, float)
        xs, ys = to_x(pts[:, 0]), to_y(pts[:, 1])
        method = "the pixel points given"
    elif colour:
        from PIL import Image

        with Image.open(path) as image:
            if image.width * image.height > MAX_IMAGE_PIXELS:
                raise SignalError("the picture is too large")
            rgb = np.asarray(image.convert("RGB"), dtype=float)
        distance = np.sqrt(((rgb - np.asarray(colour, float)[None, None, :]) ** 2).sum(axis=2))
        mask = distance <= float(tolerance)
        columns = np.where(mask.any(axis=0))[0]
        if columns.size == 0:
            raise SignalError("no pixel of that colour: check the colour (an analyze_image of the plot helps) or "
                              "raise tolerance")
        chosen = columns[np.linspace(0, columns.size - 1, min(int(samples), columns.size)).astype(int)]
        rows = np.array([np.median(np.where(mask[:, c])[0]) for c in chosen])
        xs, ys = to_x(chosen), to_y(rows)
        method = f"pixels within {tolerance} of colour {list(colour)} (median row per column)"
    else:
        raise SignalError("give points_px or colour")
    return {"method": method, "x": np.asarray(xs).tolist(), "y": np.asarray(ys).tolist(), "points": int(np.size(xs)),
            "must_confirm": "SHOW these values to the user (a table and an overlay chart) and ask them to confirm "
                            "before using them: reading a picture is approximate (about 1 px of the axis span)"}


# --------------------------------------------------------------------------- #
# Tracker projects
# --------------------------------------------------------------------------- #

def tracker(path: Path) -> dict:
    """Point masses of a Tracker .trk project with their (pixel / world) positions per frame, as stored."""
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError as exc:
        raise SignalError(f"{path.name}: not a Tracker XML project ({exc})") from None
    tracks = []
    for node in root.iter("object"):
        if not str(node.get("class") or "").endswith("PointMass"):
            continue
        name = next((p.text for p in node.findall("property") if p.get("name") == "name"), "") or "mass"
        mass = next((p.text for p in node.findall("property") if p.get("name") == "mass"), None)
        frames = []
        for prop in node.findall("property"):
            if prop.get("name") != "framedata":
                continue
            for item in prop.findall("property"):
                values = {p.get("name"): p.text for p in item.iter("property") if p.get("name") in ("x", "y")}
                index = str(item.get("name") or "").strip("[]")
                if "x" in values and "y" in values and index.isdigit():
                    frames.append({"frame": int(index), "x": float(values["x"]), "y": float(values["y"])})
        tracks.append({"name": name, "mass": float(mass) if mass else None, "frames": frames[:5000],
                       "points": len(frames)})
    rate = next((float(p.text) for p in root.iter("property") if p.get("name") in ("frame_rate", "framerate")
                 and p.text), None)
    delta = next((float(p.text) for p in root.iter("property") if p.get("name") == "delta_t" and p.text), None)
    if not tracks:
        raise SignalError(f"{path.name}: no point-mass track found")
    return {"file": path.name, "tracks": tracks, "frame_rate": rate, "delta_t_ms": delta,
            "note": "positions as stored by Tracker (image coordinates unless the project saved world ones): the "
                    "scale and origin are those of Tracker's coordinate system / calibration stick"}

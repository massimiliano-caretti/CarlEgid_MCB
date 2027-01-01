"""
Behavioural observation as MEASURABLE, OBSERVABLE descriptors, computed from landmarks and from the voice.

Video (frames of body landmarks from MediaPipe Pose and, when available, face landmarks from MediaPipe Face Mesh,
extracted offline by engine/sandbox/helpers/psychology_observe.py; coordinates normalised to the image):
  activity              speed of head, shoulders and wrists in body units (shoulder widths) per second: the session
                        median, and the stretches clearly above / below the person's OWN median (no norm, no tuned
                        threshold: median + k * MAD of the same recording)
  periodic movements    sliding 4 s windows: a point whose detrended trajectory has an autocorrelation peak >= 0.6 at
                        0.5-5 Hz and a visible amplitude is "rhythmic" there; consecutive windows make an episode
                        (body part, frequency, cycles, start / end time stamps to review)
  sudden brief moves    speed spikes far above the person's own median that last less than 0.5 s: time stamps of
                        CANDIDATES to review in the video (tic-like events are for the professional to judge)
  head toward camera    share of frames whose head orientation (nose between the ears) faces the camera: a proxy for
                        eye contact, not gaze tracking
  facial movement       range (5th-95th percentile) and mean frame-to-frame change of mouth opening, mouth width and
                        brow height in face widths (Face Mesh); coarse values from the pose face points otherwise
Voice (WAV; other formats converted with FFmpeg):
  pauses and speech     short-time energy against the recording's own noise floor: speaking share, number of pauses
                        >= 250 ms, their mean / median / longest, pauses per minute, speech rate when the transcript's
                        word count is given; pitch and loudness from Praat (parselmouth) when installed

Every result carries LIMITS: 2-D video, camera angle, lighting, culture, context, medication, disability; never an
emotion read as a fact and never a diagnosis from the face or the voice.
"""

from __future__ import annotations

import math
import wave
from pathlib import Path

import numpy as np

LIMITS = ("Measured from a 2-D recording: camera angle, distance, lighting, occlusions and frame rate change the "
          "values. Culture, context, medication, fatigue and disability (motor, visual, hearing, neurodivergence) "
          "change behaviour: compare with the same person's earlier sessions, never with a norm. These are "
          "observable descriptors for the professional, not emotions and not a diagnosis.")
BODY_POINTS = {"head": 0, "left shoulder": 11, "right shoulder": 12, "left wrist": 15, "right wrist": 16}
PERIODIC_POINTS = {"head": 0, "left hand": 15, "right hand": 16, "left foot": 27, "right foot": 28,
                   "left knee": 25, "right knee": 26}
WINDOW_S, HOP_S = 4.0, 1.0
MIN_HZ, MAX_HZ = 0.5, 5.0
PERIODIC_R = 0.6
MIN_AMPLITUDE = 0.02            # body units: smaller oscillations are landmark jitter
SPIKE_MADS, SPIKE_MAX_S = 8.0, 0.5
SPIKE_FLOOR = 0.05             # body units per second
SPIKE_CONTEXT_S = 1.0
FACING = 0.2
MIN_PAUSE_S, FRAME_S, HOP_AUDIO_S = 0.25, 0.025, 0.010


# --------------------------------------------------------------------------- #
# Landmarks
# --------------------------------------------------------------------------- #

def _point(frames: list[dict], part: str, index: int) -> np.ndarray:
    """(n, 2) array of a landmark's x, y (NaN where missing or poorly visible)."""
    out = np.full((len(frames), 2), np.nan)
    for i, frame in enumerate(frames):
        value = (frame.get(part) or {}).get(str(index))
        if value is not None and (len(value) < 3 or part != "pose" or float(value[-1]) >= 0.5):
            out[i] = (float(value[0]), float(value[1]))
    return out


def _fill(series: np.ndarray) -> np.ndarray:
    """Linear interpolation over the gaps (a whole-NaN series stays NaN)."""
    series = series.copy()
    for axis in range(series.shape[1]):
        column = series[:, axis]
        good = ~np.isnan(column)
        if good.sum() >= 2:
            series[:, axis] = np.interp(np.arange(len(column)), np.flatnonzero(good), column[good])
    return series


def body_unit(frames: list[dict]) -> float:
    left, right = _point(frames, "pose", 11), _point(frames, "pose", 12)
    widths = np.linalg.norm(left - right, axis=1)
    widths = widths[~np.isnan(widths)]
    if widths.size == 0 or float(np.median(widths)) <= 0:
        raise ValueError("no shoulders visible: the person must be in the frame (upper body)")
    return float(np.median(widths))


def _speed(series: np.ndarray, fps: float, unit: float) -> np.ndarray:
    steps = np.linalg.norm(np.diff(series, axis=0), axis=1) * fps / unit
    return np.concatenate([[0.0], steps])


def _mad(values: np.ndarray) -> float:
    values = values[~np.isnan(values)]
    if values.size == 0:
        return 0.0
    return float(np.median(np.abs(values - np.median(values))))


def _runs(mask: np.ndarray) -> list[tuple[int, int]]:
    """(start, end exclusive) of the True runs."""
    runs, start = [], None
    for i, flag in enumerate(list(mask) + [False]):
        if flag and start is None:
            start = i
        elif not flag and start is not None:
            runs.append((start, i))
            start = None
    return runs


def _clock(seconds: float) -> str:
    seconds = max(0.0, seconds)
    return f"{int(seconds // 60):02d}:{seconds % 60:04.1f}"


def activity(frames: list[dict], fps: float, unit: float) -> dict:
    speeds = np.vstack([_speed(_fill(_point(frames, "pose", i)), fps, unit) for i in BODY_POINTS.values()])
    per_frame = np.nanmean(speeds, axis=0)
    seconds = max(1, int(len(per_frame) / fps))
    per_second = np.array([np.nanmean(per_frame[int(s * fps):int((s + 1) * fps)]) for s in range(seconds)])
    median, mad = float(np.nanmedian(per_second)), _mad(per_second)
    high = per_second > median + 3 * max(mad, 1e-6)
    low = per_second < 0.25 * median
    return {"median_body_units_per_s": round(median, 3),
            "share_of_seconds_well_above_own_median": round(float(high.mean()), 3),
            "stretches_well_above": [f"{_clock(a)}-{_clock(b)}" for a, b in _runs(high) if b - a >= 2][:20],
            "stretches_very_still": [f"{_clock(a)}-{_clock(b)}" for a, b in _runs(low) if b - a >= 5][:20]}


def _autocorrelation_peak(signal: np.ndarray, fps: float) -> tuple[float, float]:
    """(r, frequency Hz) of the first autocorrelation peak >= PERIODIC_R in MIN_HZ..MAX_HZ; frequency 0 = none."""
    signal = signal - np.linspace(signal[0], signal[-1], len(signal))      # remove the drift
    signal = signal - signal.mean()
    energy = float(np.dot(signal, signal))
    if energy <= 0:
        return 0.0, 0.0
    low, high = max(1, int(fps / MAX_HZ)), min(len(signal) // 2, int(math.ceil(fps / MIN_HZ)))
    lags = list(range(max(1, low - 1), min(high + 1, len(signal) - 1) + 1))
    values = [float(np.dot(signal[:-lag], signal[lag:]) / energy) * len(signal) / (len(signal) - lag)
              for lag in lags]
    # the FIRST local maximum above the threshold is the period (later peaks are its multiples)
    for i in range(1, len(values) - 1):
        if lags[i] >= low and values[i] >= PERIODIC_R and values[i] >= values[i - 1] and values[i] >= values[i + 1]:
            curve = values[i - 1] - 2 * values[i] + values[i + 1]
            shift = 0.5 * (values[i - 1] - values[i + 1]) / curve if curve else 0.0   # parabolic refinement
            return values[i], fps / (lags[i] + max(-0.5, min(0.5, shift)))
    return (max(values), 0.0) if values else (0.0, 0.0)


def periodic_movements(frames: list[dict], fps: float, unit: float) -> list[dict]:
    window, hop = int(WINDOW_S * fps), max(1, int(HOP_S * fps))
    episodes = []
    for name, index in PERIODIC_POINTS.items():
        raw = _point(frames, "pose", index)
        if np.isnan(raw).mean() > 0.5 or len(raw) < window:
            continue
        series = _fill(raw) / unit
        hits = []
        for start in range(0, len(series) - window + 1, hop):
            chunk = series[start:start + window]
            axis = int(np.argmax(np.nanstd(chunk, axis=0)))
            signal = chunk[:, axis]
            if float(np.std(signal)) < MIN_AMPLITUDE / 2:
                continue
            r, hz = _autocorrelation_peak(signal, fps)
            if hz and r >= PERIODIC_R:
                hits.append((start, start + window, hz, float(np.std(signal) * 2 * math.sqrt(2))))
        merged: list[list] = []
        for start, end, hz, amplitude in hits:
            if merged and start <= merged[-1][1]:
                merged[-1][1] = end
                merged[-1][2].append(hz)
                merged[-1][3].append(amplitude)
            else:
                merged.append([start, end, [hz], [amplitude]])
        for start, end, hzs, amplitudes in merged:
            frequency = float(np.median(hzs))
            duration = (end - start) / fps
            episodes.append({"body_part": name, "start": _clock(start / fps), "end": _clock(end / fps),
                             "duration_s": round(duration, 1), "frequency_hz": round(frequency, 2),
                             "cycles": int(round(frequency * duration)),
                             "peak_to_peak_body_units": round(float(np.median(amplitudes)), 3)})
    return sorted(episodes, key=lambda e: e["start"])


def sudden_movements(frames: list[dict], fps: float, unit: float) -> dict:
    events = []
    for name, index in BODY_POINTS.items():
        speed = _speed(_fill(_point(frames, "pose", index)), fps, unit)
        # the floor keeps a perfectly still recording (MAD 0) from turning landmark noise into events
        median, mad = float(np.nanmedian(speed)), max(_mad(speed), SPIKE_FLOOR)
        spikes = speed > median + SPIKE_MADS * mad
        calm = median + 2 * mad
        around = max(1, int(fps * SPIKE_CONTEXT_S))
        for start, end in _runs(spikes):
            context = np.concatenate([speed[max(0, start - around):start], speed[end + 1:end + 1 + around]])
            # brief AND isolated: the movement around it is calm (not part of a continuous or rhythmic movement)
            if (end - start) / fps <= SPIKE_MAX_S and (context.size == 0 or float(np.mean(context)) <= calm):
                events.append({"body_part": name, "time": _clock(start / fps),
                               "peak_body_units_per_s": round(float(speed[start:end].max()), 2)})
    minutes = max(len(frames) / fps / 60, 1 / 60)
    return {"candidates": sorted(events, key=lambda e: e["time"])[:60],
            "per_minute": round(len(events) / minutes, 2),
            "note": "brief movements far above this person's own movement level: review them in the video"}


def head_toward_camera(frames: list[dict]) -> dict:
    nose, left, right = _point(frames, "pose", 0), _point(frames, "pose", 7), _point(frames, "pose", 8)
    distance = np.abs(left[:, 0] - right[:, 0])
    usable = ~(np.isnan(nose[:, 0]) | np.isnan(distance)) & (np.nan_to_num(distance) > 0)
    if usable.sum() == 0:
        return {"share": None, "note": "ears not visible: head orientation not measured"}
    ratio = (nose[usable, 0] - (left[usable, 0] + right[usable, 0]) / 2) / distance[usable]
    return {"share": round(float((np.abs(ratio) < FACING).mean()), 3), "frames_measured": int(usable.sum()),
            "note": "head turned toward the camera (a proxy for eye contact, not gaze tracking)"}


def _distance(frames: list[dict], part: str, a: int, b: int) -> np.ndarray:
    return np.linalg.norm(_point(frames, part, a) - _point(frames, part, b), axis=1)


def facial_movement(frames: list[dict]) -> dict:
    if any(frame.get("face") for frame in frames):
        width = _distance(frames, "face", 234, 454)
        measures = {"mouth_opening": _distance(frames, "face", 13, 14) / width,
                    "mouth_width": _distance(frames, "face", 61, 291) / width,
                    "brow_height": (_distance(frames, "face", 105, 159) + _distance(frames, "face", 334, 386))
                    / 2 / width}
        source = "Face Mesh landmarks"
    else:
        width = _distance(frames, "pose", 7, 8)
        measures = {"mouth_width": _distance(frames, "pose", 9, 10) / width}
        source = "pose face points (coarse: no Face Mesh)"
    out: dict = {"source": source, "unit": "face widths"}
    for name, values in measures.items():
        values = values[~np.isnan(values)]
        if values.size < 5:
            continue
        out[name] = {"range_p5_p95": round(float(np.percentile(values, 95) - np.percentile(values, 5)), 4),
                     "mean_change_per_frame": round(float(np.mean(np.abs(np.diff(values)))), 5)}
    if len(out) == 2:
        out["note"] = "face not visible enough to measure"
    return out


def video_descriptors(frames: list[dict], fps: float) -> dict:
    if fps <= 0 or len(frames) < fps * 2:
        raise ValueError("the recording is too short (at least 2 seconds of frames)")
    unit = body_unit(frames)
    return {"duration_s": round(len(frames) / fps, 1), "frames": len(frames), "fps": round(fps, 2),
            "frames_with_body": int(sum(1 for f in frames if f.get("pose"))),
            "activity": activity(frames, fps, unit),
            "periodic_movements": periodic_movements(frames, fps, unit),
            "sudden_brief_movements": sudden_movements(frames, fps, unit),
            "head_toward_camera": head_toward_camera(frames),
            "facial_movement": facial_movement(frames),
            "limits": LIMITS}


# --------------------------------------------------------------------------- #
# Voice
# --------------------------------------------------------------------------- #

def read_wav(path: Path) -> tuple[np.ndarray, int]:
    """Mono float samples (-1..1) and the sample rate of a PCM WAV file."""
    with wave.open(str(path), "rb") as handle:
        rate, width, channels = handle.getframerate(), handle.getsampwidth(), handle.getnchannels()
        raw = handle.readframes(handle.getnframes())
    if width == 2:
        data = np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
    elif width == 1:
        data = (np.frombuffer(raw, dtype=np.uint8).astype(np.float64) - 128) / 128.0
    elif width == 3:                                    # 24-bit PCM: little-endian triplets, sign-extended
        triplets = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3).astype(np.int32)
        values = triplets[:, 0] | (triplets[:, 1] << 8) | (triplets[:, 2] << 16)
        data = np.where(values >= 1 << 23, values - (1 << 24), values).astype(np.float64) / 8388608.0
    elif width == 4:
        data = np.frombuffer(raw, dtype="<i4").astype(np.float64) / 2147483648.0
    else:
        raise ValueError(f"{width * 8}-bit WAV is not supported: convert it to 16-bit PCM")
    if channels > 1:
        data = data.reshape(-1, channels).mean(axis=1)
    return data, rate


def speech_measures(samples: np.ndarray, rate: int, words: int | None = None) -> dict:
    frame, hop = max(1, int(FRAME_S * rate)), max(1, int(HOP_AUDIO_S * rate))
    if len(samples) < rate:
        raise ValueError("the recording is shorter than one second")
    count = 1 + (len(samples) - frame) // hop
    # RMS of every frame from a cumulative sum of the squares: one pass, not one slice per frame
    squares = np.concatenate([[0.0], np.cumsum(np.asarray(samples, dtype=np.float64) ** 2)])
    starts = np.arange(count) * hop
    energy = np.sqrt(np.maximum(squares[starts + frame] - squares[starts], 0.0) / frame)
    db = 20 * np.log10(np.maximum(energy, 1e-9))
    floor, loud = float(np.percentile(db, 10)), float(np.percentile(db, 90))
    if loud - floor < 6:
        raise ValueError("no clear speech above the background noise")
    speech = db > floor + 0.3 * (loud - floor)
    # short dips inside a word are not pauses
    for start, end in _runs(~speech):
        if (end - start) * HOP_AUDIO_S < 0.15 and start > 0 and end < len(speech):
            speech[start:end] = True
    voiced = _runs(speech)
    if not voiced:
        raise ValueError("no speech found")
    first, last = voiced[0][0], voiced[-1][1]
    pauses = [(end - start) * HOP_AUDIO_S for start, end in _runs(~speech[first:last])
              if (end - start) * HOP_AUDIO_S >= MIN_PAUSE_S]
    duration = len(samples) / rate
    speaking = float(speech.sum() * HOP_AUDIO_S)
    out = {"duration_s": round(duration, 2), "speaking_time_s": round(speaking, 2),
           "speaking_share": round(speaking / duration, 3), "speech_segments": len(voiced),
           "pauses": len(pauses), "pauses_per_minute": round(len(pauses) / (duration / 60), 2),
           "pause_mean_s": round(float(np.mean(pauses)), 2) if pauses else 0.0,
           "pause_median_s": round(float(np.median(pauses)), 2) if pauses else 0.0,
           "longest_pause_s": round(float(max(pauses)), 2) if pauses else 0.0}
    if words:
        out["words_per_minute_total"] = round(words / (duration / 60), 1)
        out["words_per_minute_speaking"] = round(words / max(speaking / 60, 1e-6), 1)
    return out


def to_wav(path: Path, scratch: Path) -> Path:
    """A 16 kHz mono WAV of any recording (FFmpeg) unless it is already a PCM WAV."""
    if path.suffix.lower() == ".wav":
        try:
            with wave.open(str(path), "rb"):
                return path
        except (wave.Error, EOFError):
            pass
    from engine.core.platform import processes, program_paths

    ffmpeg = program_paths.which("ffmpeg")
    if not ffmpeg:
        raise ValueError(f"{path.suffix} recordings need FFmpeg to be converted (not installed)")
    scratch.mkdir(parents=True, exist_ok=True)
    target = scratch / f"{path.stem}_voice_{abs(hash(str(path))) % 10 ** 8}.wav"
    processes.run([ffmpeg, "-y", "-loglevel", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", "16000",
                    str(target)], check=True, timeout=600)
    return target

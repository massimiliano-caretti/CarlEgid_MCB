"""
Data sonification by parameter mapping: REAL measured values become notes, by a mapping that is stated and returned
(the standard approach of the field: parameter-mapping sonification, Hermann, Hunt & Neuhoff (eds.), The
Sonification Handbook, Logos Verlag Berlin, 2011). Nothing is invented: every note comes from one data point.

  load_series   a spectrum or a two-column file (x, y) through engine/formats/scientific_files/spectra.py (CSV / TXT
                / TSV, JCAMP-DX, OMNIC .spa, .spc, Bruker OPUS); an infrared x axis in um / nm is turned into cm-1
                (engine/formats/scientific_files/ftir.py), and a transmittance y (bands point down) is recognised
  peaks         local maxima of the band signal (y, or its mirror when the bands point down) with their topographic
                prominence (as scipy.signal.peak_prominences defines it, computed here with numpy so the result is
                the same on every computer); kept when the prominence is at least min_prominence of the signal
                range, the `count` most prominent, played in x order
  sonify        the mapping, with its parameters and defaults:
                  x position  -> pitch: the position of the peak on the WHOLE x range of the data (linear, or
                                 logarithmic with log_x), quantised to the notes of `key` (tonic + scale, e.g.
                                 "C major", "A minor pentatonic", "D dorian") between low and high (C3-C6);
                                 a higher x gives a higher note (reverse=True plays from the highest x down, the
                                 order of an infrared plot)
                  intensity   -> loudness and length: h = prominence / the largest prominence kept (a band list:
                                 the value scaled to its range), velocity 40 + 87 h, duration 0.5 + 1.5 h beats
                                 rounded to a quarter beat
                The result is a create_midi score (engine/formats/midi/score.py) and the table of which data point
                became which note; instruments, harmony or a drone are creative choices added on top of it.
"""

from __future__ import annotations

import math
import re
from pathlib import Path

import numpy as np

from engine.domains.arts.music import MusicError
from engine.domains.arts.music.harmony import SCALES, scale_name
from engine.formats.midi.theory import note_name

MAX_NOTES = 64
DEFAULT_PEAKS = 12
DEFAULT_RANGE = "C3-C6"
MIN_PROMINENCE = 0.03                    # as engine/formats/scientific_files/ftir.py PROMINENCE_SHARE
MAX_CANDIDATES = 2000
MIN_DETECT_POINTS = 20                   # an inline series shorter than this is not checked for transmittance dips
VELOCITY_LOW, VELOCITY_SPAN = 40, 87
BEATS_LOW, BEATS_SPAN = 0.5, 1.5
BANDS = ("auto", "up", "down")
LETTER_PC = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
KEY_PATTERN = re.compile(r"^\s*([A-Ga-g])([#b♯♭]?)\s*(.*?)\s*$")
SHORT_SCALES = {"": "major", "m": "natural minor", "min": "natural minor", "maj": "major"}


def load_series(path: Path) -> dict:
    """{"x", "y", "x_unit", "y_kind", "kind_note", "source"} of a spectrum or a two-column file."""
    from engine.formats.scientific_files import ScienceError
    from engine.formats.scientific_files.ftir import wavenumbers, y_kind
    from engine.formats.scientific_files.spectra import read_spectrum

    try:
        spectrum = read_spectrum(Path(path))
    except ScienceError as exc:
        raise MusicError(f"{Path(path).name}: {exc}") from exc
    x, x_unit, _x_note = wavenumbers(spectrum)
    y = np.asarray(spectrum.y, dtype=float)
    kind, _label, note = y_kind(spectrum, y)
    return {"x": np.asarray(x, dtype=float), "y": y, "x_unit": x_unit, "y_kind": kind, "kind_note": note,
            "source": f"{Path(path).name} ({spectrum.source})"}


def series_from_values(values, x=None) -> dict:
    """The same shape from an inline series: values = y, x = their positions (omitted: 0, 1, 2...)."""
    from engine.formats.scientific_files.ftir import y_kind
    from engine.formats.scientific_files.spectra import Spectrum

    try:
        y = np.asarray([float(v) for v in values or []], dtype=float)
        xs = np.asarray([float(v) for v in x], dtype=float) if x else np.arange(y.size, dtype=float)
    except (TypeError, ValueError) as exc:
        raise MusicError(f"values and x must be numbers: {exc}") from exc
    if y.size == 0:
        raise MusicError("values is empty")
    if xs.size != y.size:
        raise MusicError(f"x has {xs.size} numbers and values {y.size}: they must pair up")
    kind, note = "absorbance", "a short series: bands up unless bands=down"
    if y.size >= MIN_DETECT_POINTS:                             # a few values say nothing about a baseline
        kind, _label, note = y_kind(Spectrum(x=xs, y=y, source="values"), y)
    return {"x": xs, "y": y, "x_unit": "", "y_kind": kind, "kind_note": note, "source": "the values given"}


def scale_pitches(key: str, low: int, high: int) -> tuple[list[int], str]:
    """(the MIDI notes of the key's scale from low to high, the key label), e.g. "A minor pentatonic"."""
    match = KEY_PATTERN.match(str(key or "C major"))
    if not match:
        raise MusicError(f"'{key}' is not a key: give a tonic and a scale, e.g. C major, A minor pentatonic")
    letter, accidental, rest = match.group(1).upper(), match.group(2), match.group(3).lower()
    tonic = (LETTER_PC[letter] + {"#": 1, "♯": 1, "b": -1, "♭": -1}.get(accidental, 0)) % 12
    scale = scale_name(SHORT_SCALES.get(rest, rest))
    steps = SCALES[scale]
    pitches = [p for p in range(max(0, low), min(127, high) + 1) if (p - tonic) % 12 in steps]
    if len(pitches) < 2:
        raise MusicError(f"the range {note_name(low)}-{note_name(high)} holds fewer than two notes of {key}")
    return pitches, f"{letter}{accidental} {scale}"


def prominence(signal: np.ndarray, index: int) -> float:
    """Topographic prominence: the height above the higher of the lowest points reached before a higher sample."""
    height = signal[index]
    left_higher = np.flatnonzero(signal[:index] > height)
    right_higher = np.flatnonzero(signal[index + 1:] > height)
    left_start = left_higher[-1] + 1 if left_higher.size else 0
    right_end = index + 1 + right_higher[0] if right_higher.size else signal.size
    return float(height - max(signal[left_start:index + 1].min(), signal[index:right_end].min()))


def peaks(signal: np.ndarray, count: int, min_prominence: float = MIN_PROMINENCE) -> list[tuple[int, float]]:
    """(index, prominence) of the `count` most prominent local maxima, in index order (a plateau: its middle)."""
    found, i, n = [], 1, signal.size
    while i < n - 1:
        if signal[i] > signal[i - 1]:
            j = i
            while j + 1 < n and signal[j + 1] == signal[i]:
                j += 1
            if j + 1 < n and signal[j + 1] < signal[i]:
                found.append((i + j) // 2)
            i = j + 1
        else:
            i += 1
    if len(found) > MAX_CANDIDATES:
        found = sorted(found, key=lambda k: -signal[k])[:MAX_CANDIDATES]
    span = float(signal.max() - signal.min()) or 1.0
    rows = [(k, prominence(signal, k)) for k in found]
    rows = [row for row in rows if row[1] >= min_prominence * span]
    rows = sorted(rows, key=lambda row: (-row[1], row[0]))[:count]
    return sorted(rows)


def _position(value: float, low: float, high: float, log_x: bool) -> float:
    if high <= low:
        return 0.5
    if log_x:
        return (math.log(value) - math.log(low)) / (math.log(high) - math.log(low))
    return (value - low) / (high - low)


def sonify(series: dict, key: str = "C major", low: int = 48, high: int = 84, count: int = DEFAULT_PEAKS,
           bands: str = "auto", log_x: bool = False, reverse: bool = False, min_prominence: float = MIN_PROMINENCE,
           tempo: float = 90.0, instrument: str = "piano", title: str = "Sonification") -> tuple[dict, dict]:
    """(create_midi score, report: the method, its parameters, which data point became which note)."""
    good = np.isfinite(series["x"]) & np.isfinite(series["y"])
    order = np.argsort(series["x"][good], kind="stable")
    x, y = series["x"][good][order], series["y"][good][order]
    if x.size == 0:
        raise MusicError("no finite data points")
    if bands not in BANDS:
        raise MusicError(f"bands must be one of {', '.join(BANDS)}")
    down = bands == "down" or (bands == "auto" and series.get("y_kind") == "transmittance")
    signal = -y if down else y
    if log_x and x.min() <= 0:
        raise MusicError("log_x needs positive x values")
    count = max(0, min(MAX_NOTES, int(count)))
    if count == 0:                                              # a band list: every point is a note
        if x.size > MAX_NOTES:
            raise MusicError(f"{x.size} points: at most {MAX_NOTES} play one note each; pick peaks with peaks=N")
        span = float(signal.max() - signal.min())
        chosen = [(k, (float(signal[k] - signal.min()) / span) if span else 1.0) for k in range(x.size)]
        weights = [weight for _, weight in chosen]
        picked = "every point (a band list)"
    else:
        if x.size < 3:
            raise MusicError("peak picking needs at least 3 points (a band list: peaks=0)")
        chosen = peaks(signal, count, min_prominence)
        if not chosen:
            raise MusicError("no peak above the prominence threshold: lower min_prominence")
        top = max(p for _, p in chosen) or 1.0
        weights = [p / top for _, p in chosen]
        picked = f"the {len(chosen)} most prominent peaks (prominence >= {min_prominence:.0%} of the signal range)"
    pitches, key_label = scale_pitches(key, low, high)
    x_low, x_high = float(x.min()), float(x.max())
    rows, notes, beat = [], [], 0.0
    sequence = list(zip(chosen, weights))
    if reverse:
        sequence.reverse()
    for (index, measure), weight in sequence:
        position = _position(float(x[index]), x_low, x_high, log_x)
        pitch = pitches[int(round(position * (len(pitches) - 1)))]
        velocity = int(round(VELOCITY_LOW + VELOCITY_SPAN * weight))
        beats = round((BEATS_LOW + BEATS_SPAN * weight) * 4) / 4
        notes.append({"pitch": pitch, "start": beat, "duration": beats, "velocity": velocity})
        row = {"x": round(float(x[index]), 6), "y": round(float(y[index]), 6), "note": note_name(pitch),
               "midi": pitch, "beat": beat, "beats": beats, "velocity": velocity}
        if count:
            row["prominence"] = round(float(measure), 6)
        rows.append(row)
        beat += beats
    score = {"title": title, "tempo": float(tempo), "time_signature": "4/4",
             "tracks": [{"name": "Data", "instrument": instrument or "piano", "notes": notes}]}
    unit = f" {series['x_unit']}" if series.get("x_unit") and series["x_unit"] != "unknown" else ""
    report = {
        "method": "parameter-mapping sonification (Hermann, Hunt & Neuhoff (eds.), The Sonification Handbook, "
                  "2011): each note is one data point",
        "data": {"source": series.get("source", ""), "points": int(x.size), "x_range": [x_low, x_high],
                 "bands": "down (dips: " + series.get("kind_note", "chosen") + ")" if down else "up"},
        "mapping": {"selection": picked,
                    "x -> pitch": f"position on {x_low:g}-{x_high:g}{unit} ({'log' if log_x else 'linear'}) -> "
                                  f"{key_label} from {note_name(pitches[0])} to {note_name(pitches[-1])}, higher x = "
                                  "higher note",
                    "intensity -> velocity, duration": f"h in 0-1 -> velocity {VELOCITY_LOW}-"
                                                       f"{VELOCITY_LOW + VELOCITY_SPAN}, {BEATS_LOW:g}-"
                                                       f"{BEATS_LOW + BEATS_SPAN:g} beats",
                    "order": "x descending" if reverse else "x ascending", "tempo": float(tempo),
                    "instrument": instrument or "piano"},
        "notes": rows,
    }
    return score, report

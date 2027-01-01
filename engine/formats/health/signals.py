"""
The common model of a biosignal recording (EDF / EDF+ / BDF, WFDB, HL7 aECG) and what is done with it: the summary
in words, the per-channel statistics and the window of samples a plot draws.

A reader returns a Recording: channels (name, unit, sampling rate, physical range), the duration, annotations, the
header facts, the identifiers of the patient kept apart (`patient`: masked in the description unless asked) and a
`read(channel, start_sample, count)` function giving PHYSICAL values (the digital values already scaled), so the big
files are never loaded whole: the statistics walk the channel in blocks.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Callable

import numpy as np

from engine.formats.health.privacy import MASKED, NOT_A_MEDICAL_DEVICE

STATS_BLOCK_SAMPLES = 1 << 20                  # samples read at once while computing the statistics
MAX_STATS_SAMPLES = 50_000_000                 # beyond this per channel the statistics use evenly spread blocks
MAX_ANNOTATIONS_LISTED = 40
CLIPPING_SHARE = 0.005                         # above this share of samples at the range limits: possible clipping
ECG_LEADS = {"i", "ii", "iii", "avr", "avl", "avf", "v1", "v2", "v3", "v4", "v5", "v6", "mli", "mlii", "mliii",
             "ecg", "ekg", "ecg1", "ecg2", "ecg i", "ecg ii", "v", "d1", "d2", "d3", "x", "y", "z"}


class SignalError(ValueError):
    """The recording cannot be read (damaged, unsupported variant): the message says why."""


@dataclass
class Channel:
    name: str
    unit: str = ""
    fs: float = 0.0                            # samples per second
    samples: int = 0
    transducer: str = ""
    prefilter: str = ""
    physical_range: tuple[float, float] | None = None
    digital_range: tuple[int, int] | None = None


@dataclass
class Annotation:
    onset: float                               # seconds from the start
    duration: float | None
    text: str
    channel: str = ""


@dataclass
class Recording:
    format: str
    channels: list[Channel]
    duration_s: float
    read: Callable[[int, int, int], np.ndarray]
    annotations: list[Annotation] = field(default_factory=list)
    info: list[tuple[str, str]] = field(default_factory=list)      # header facts shown as they are
    patient: list[tuple[str, str]] = field(default_factory=list)   # identifiers: masked unless asked
    notes: list[str] = field(default_factory=list)
    ecg: bool = False                          # drawn on ECG paper
    annotation_counts: dict[str, int] = field(default_factory=dict)
    markers: list[Annotation] = field(default_factory=list)       # beat labels: plotted, counted, not listed


def is_ecg_lead(name: str) -> bool:
    name = name.strip().lower().replace("lead ", "")
    return name in ECG_LEADS or name.startswith(("ecg", "ekg"))


def looks_like_ecg(recording: Recording) -> bool:
    """Every channel is an ECG lead (a sleep recording with one ECG channel is not an ECG recording)."""
    return bool(recording.channels) and all(is_ecg_lead(c.name) for c in recording.channels)


def to_millivolts(values: np.ndarray, unit: str) -> np.ndarray | None:
    """Values in mV (ECG paper), None when the unit is not a voltage."""
    factor = {"v": 1000.0, "mv": 1.0, "uv": 0.001, "µv": 0.001, "μv": 0.001, "nv": 1e-6}.get(unit.strip().lower())
    return None if factor is None else values * factor


def channel_stats(recording: Recording, index: int) -> dict:
    """min, max, mean, SD and the share of samples at the digital limits (clipping), from blocks of the channel."""
    channel = recording.channels[index]
    total = channel.samples
    if total <= 0:
        return {}
    starts = range(0, total, STATS_BLOCK_SAMPLES)
    if total > MAX_STATS_SAMPLES:
        step = total / (MAX_STATS_SAMPLES / STATS_BLOCK_SAMPLES)
        starts = [int(i * step) for i in range(int(MAX_STATS_SAMPLES / STATS_BLOCK_SAMPLES))]
    count = 0
    mean = 0.0
    m2 = 0.0                                   # sum of squared deviations (Chan et al.: exact for large offsets)
    low = math.inf
    high = -math.inf
    nan = 0
    edges = 0
    limits = None
    if channel.physical_range and channel.physical_range[0] != channel.physical_range[1]:
        lo, hi = sorted(channel.physical_range)
        margin = (hi - lo) * 1e-6
        limits = (lo + margin, hi - margin)
    for start in starts:
        block = np.asarray(recording.read(index, start, min(STATS_BLOCK_SAMPLES, total - start)), dtype=np.float64)
        if block.size == 0:
            continue
        good = block[np.isfinite(block)]
        nan += block.size - good.size
        if good.size == 0:
            continue
        block_mean = float(good.mean())
        block_m2 = float(np.square(good - block_mean).sum())
        total_count = count + good.size
        delta = block_mean - mean
        mean += delta * good.size / total_count
        m2 += block_m2 + delta * delta * count * good.size / total_count
        count = total_count
        low = min(low, float(good.min()))
        high = max(high, float(good.max()))
        if limits is not None:
            # flat runs at the limits (two neighbours there), not the single peak sample of a full-range wave
            at = (good <= limits[0]) | (good >= limits[1])
            edges += int(np.count_nonzero(at[1:] & at[:-1]))
    if count == 0:
        return {"missing": nan}
    sd = math.sqrt(max(0.0, m2 / count))
    stats = {"min": low, "max": high, "mean": mean, "sd": sd, "n": count, "sampled": total > MAX_STATS_SAMPLES}
    if nan:
        stats["missing"] = nan
    if edges / count > CLIPPING_SHARE:
        stats["at_limits"] = edges / count
    return stats


def _number(value: float) -> str:
    if value == 0 or not math.isfinite(value):
        return f"{value:g}"
    magnitude = abs(value)
    if magnitude >= 1000 or magnitude < 0.01:
        return f"{value:.4g}"
    return f"{value:.3f}".rstrip("0").rstrip(".")


def _duration(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    if seconds < 120:
        return f"{seconds:.3g} s"
    hours, rest = divmod(int(round(seconds)), 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}h {minutes:02d}m {secs:02d}s" if hours else f"{minutes}m {secs:02d}s"


def describe_recording(recording: Recording, name: str, show_identifiers: bool = False, stats: bool = True,
                       max_channels: int = 64) -> str:
    """The recording in words for the model: header, patient (masked), channels with statistics, annotations."""
    lines = [NOT_A_MEDICAL_DEVICE,
             f"{recording.format} recording {name}: {len(recording.channels)} channels, duration "
             f"{_duration(recording.duration_s)}" + (" (ECG)" if recording.ecg else "")]
    for key, value in recording.info:
        if value:
            lines.append(f"{key}: {value}")
    if recording.patient:
        shown = [(k, v) for k, v in recording.patient if v]
        if shown:
            if show_identifiers:
                lines.append("Patient (shown on request): " + "; ".join(f"{k} {v}" for k, v in shown))
            else:
                lines.append("Patient: " + "; ".join(f"{k} {MASKED}" for k, _ in shown)
                             + " (identifiers hidden; shown only if the user asks: show_identifiers)")
    lines.append("Channels:")
    for index, channel in enumerate(recording.channels[:max_channels]):
        text = f"  {index + 1}. {channel.name or '(no label)'}"
        details = []
        if channel.fs:
            details.append(f"{_number(channel.fs)} Hz")
        if channel.unit:
            details.append(channel.unit)
        if channel.transducer:
            details.append(channel.transducer)
        if channel.prefilter:
            details.append(f"filter {channel.prefilter}")
        if details:
            text += " (" + ", ".join(details) + ")"
        if stats:
            values = channel_stats(recording, index)
            if values.get("n"):
                unit = f" {channel.unit}" if channel.unit else ""
                text += (f": min {_number(values['min'])}, max {_number(values['max'])}, mean "
                         f"{_number(values['mean'])}, SD {_number(values['sd'])}{unit}")
                if values.get("sampled"):
                    text += " (from evenly spread blocks)"
                if values.get("at_limits"):
                    text += f"; {values['at_limits']:.1%} of the samples at the range limits (possible clipping)"
            if values.get("missing"):
                text += f"; {values['missing']} samples missing"
        lines.append(text)
    if len(recording.channels) > max_channels:
        lines.append(f"  ... {len(recording.channels) - max_channels} more channels")
    if recording.annotation_counts:
        lines.append("Annotation counts: " + ", ".join(f"{k} {v}" for k, v in
                                                       sorted(recording.annotation_counts.items(), key=lambda kv: -kv[1])))
    if recording.annotations:
        lines.append(f"Annotations ({len(recording.annotations)}, as recorded in the file):")
        for item in recording.annotations[:MAX_ANNOTATIONS_LISTED]:
            span = f" for {_number(item.duration)} s" if item.duration else ""
            where = f" [{item.channel}]" if item.channel else ""
            when = ("(no time)" if math.isnan(item.onset) else
                    _duration(item.onset) if item.onset >= 120 else _number(item.onset) + " s")
            lines.append(f"  {when}{span}{where}: {item.text}")
        if len(recording.annotations) > MAX_ANNOTATIONS_LISTED:
            lines.append(f"  ... {len(recording.annotations) - MAX_ANNOTATIONS_LISTED} more annotations")
    lines += recording.notes
    return "\n".join(lines)


def short_description(recording: Recording, name: str) -> str:
    """One line for an uploaded recording (no identifiers)."""
    rates = sorted({_number(c.fs) for c in recording.channels if c.fs})
    labels = ", ".join(c.name for c in recording.channels[:8] if c.name)
    more = "..." if len(recording.channels) > 8 else ""
    text = (f"{recording.format} recording: {len(recording.channels)} channels ({labels}{more}), "
            f"{_duration(recording.duration_s)}" + (f", {'/'.join(rates)} Hz" if rates else ""))
    if recording.annotations or recording.annotation_counts:
        text += f", {len(recording.annotations) or sum(recording.annotation_counts.values())} annotations"
    return text + ". Health data: identifiers masked. " + NOT_A_MEDICAL_DEVICE


def select_channels(recording: Recording, wanted: list | None) -> list[int]:
    """Channel indices from names (case-insensitive) or 1-based numbers; [] / None = all."""
    if not wanted:
        return list(range(len(recording.channels)))
    names = {c.name.strip().lower(): i for i, c in enumerate(recording.channels)}
    chosen = []
    for item in wanted:
        if isinstance(item, int) or (isinstance(item, str) and item.strip().isdigit()):
            index = int(item) - 1
            if 0 <= index < len(recording.channels):
                chosen.append(index)
        elif isinstance(item, str) and item.strip().lower() in names:
            chosen.append(names[item.strip().lower()])
    if not chosen:
        raise SignalError("none of the channels asked exists: " + ", ".join(c.name for c in recording.channels))
    return list(dict.fromkeys(chosen))


def window(recording: Recording, index: int, start_s: float, duration_s: float) -> tuple[np.ndarray, float]:
    """The physical samples of a channel between start_s and start_s + duration_s, and the start time of the first."""
    channel = recording.channels[index]
    if channel.fs <= 0 or channel.samples <= 0:
        return np.zeros(0), start_s
    first = max(0, min(channel.samples, int(round(start_s * channel.fs))))
    count = max(0, min(channel.samples - first, int(round(duration_s * channel.fs))))
    return np.asarray(recording.read(index, first, count), dtype=np.float64), first / channel.fs

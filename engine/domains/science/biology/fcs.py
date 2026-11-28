"""
Flow cytometry Standard files (FCS 2.0 / 3.0 / 3.1), read and written without extra libraries.

Layout: HEADER (version + six ASCII offsets: TEXT, DATA, ANALYSIS) -> TEXT segment (key / value pairs separated by
the delimiter that is its first byte; a doubled delimiter is a literal one) -> DATA segment in list mode ($MODE L):
$TOT events x $PAR parameters, $DATATYPE F (float32) / D (float64) / I (unsigned integers of $PnB bits, masked by
$PnR when the range is a power of two), byte order $BYTEORD (1,2,3,4 = little endian). FCS 3.x files larger than
99,999,999 bytes keep the DATA offsets in $BEGINDATA / $ENDDATA.

Gating here is rectangular / threshold gating on the raw (or compensated, when the file carries $SPILLOVER and the
user asks) channel values, applied in sequence (each gate on the events of the previous one), with counts and
percentages of the parent and of all events. Writing produces FCS 3.1 float files (an exported population).
fcsparser / FlowKit, when installed in the agent environment, read the same files for deeper work (transforms,
polygon gates, GatingML).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from engine.domains.science.biology.numeric import BiologyError, Report

MAX_EVENTS_READ = 20_000_000


@dataclass
class FcsFile:
    version: str
    text: dict[str, str]
    names: list[str]                        # $PnN (short names)
    labels: list[str]                       # $PnS (stain / marker) or ""
    data: np.ndarray                        # events x parameters, float64
    notes: list[str] = field(default_factory=list)

    def channel(self, name: str) -> int:
        wanted = str(name).strip().lower()
        for index, (short, label) in enumerate(zip(self.names, self.labels)):
            if wanted in (short.lower(), label.lower()):
                return index
        raise BiologyError(f"no channel {name!r}: channels are " + ", ".join(
            f"{n}" + (f" ({lab})" if lab else "") for n, lab in zip(self.names, self.labels)))


def _parse_text(raw: bytes) -> dict[str, str]:
    if not raw:
        raise BiologyError("empty TEXT segment")
    text = raw.decode("utf-8", errors="replace")
    delimiter = text[0]
    parts, current, i = [], [], 1
    while i < len(text):
        char = text[i]
        if char == delimiter:
            if i + 1 < len(text) and text[i + 1] == delimiter:      # escaped delimiter
                current.append(delimiter)
                i += 2
                continue
            parts.append("".join(current))
            current = []
        else:
            current.append(char)
        i += 1
    if current:
        parts.append("".join(current))
    return {parts[j].strip().upper(): parts[j + 1].strip() for j in range(0, len(parts) - 1, 2)}


def read_fcs(path: Path) -> FcsFile:
    raw = Path(path).read_bytes()
    version = raw[:6].decode("ascii", errors="replace")
    if not version.startswith("FCS"):
        raise BiologyError(f"{Path(path).name} is not an FCS file (header {version!r})")
    try:
        offsets = [int(raw[10 + 8 * i:18 + 8 * i].decode("ascii").strip() or 0) for i in range(4)]
    except ValueError as exc:
        raise BiologyError("unreadable FCS header offsets") from exc
    text = _parse_text(raw[offsets[0]:offsets[1] + 1])
    begin, end = offsets[2], offsets[3]
    if begin == 0 or end == 0:
        begin, end = int(text.get("$BEGINDATA", 0)), int(text.get("$ENDDATA", 0))
    mode = text.get("$MODE", "L").upper()
    if mode != "L":
        raise BiologyError(f"FCS $MODE {mode} (histogram mode) is not supported: only list-mode files")
    count, events = int(text.get("$PAR", 0)), int(text.get("$TOT", 0))
    if count <= 0:
        raise BiologyError("the file declares no parameters ($PAR)")
    if events > MAX_EVENTS_READ:
        raise BiologyError(f"{events} events: too many to read here; use FlowKit in run_python")
    order = text.get("$BYTEORD", "1,2,3,4").replace(" ", "")
    endian = "<" if order.startswith("1") else ">"
    kind = text.get("$DATATYPE", "F").upper()
    bits = [int(text.get(f"$P{i}B", "32") or 32) for i in range(1, count + 1)]
    names = [text.get(f"$P{i}N", f"P{i}") for i in range(1, count + 1)]
    labels = [text.get(f"$P{i}S", "") for i in range(1, count + 1)]
    segment = raw[begin:end + 1]
    if kind in ("F", "D"):
        dtype = np.dtype(f"{endian}{'f4' if kind == 'F' else 'f8'}")
        values = np.frombuffer(segment[:events * count * dtype.itemsize], dtype=dtype)
    elif kind == "I":
        if len(set(bits)) != 1 or bits[0] not in (8, 16, 32, 64):
            raise BiologyError(f"integer FCS data with mixed / unusual bit widths {sorted(set(bits))}: read it with "
                               "fcsparser or FlowKit in run_python")
        dtype = np.dtype(f"{endian}u{bits[0] // 8}")
        values = np.frombuffer(segment[:events * count * dtype.itemsize], dtype=dtype).astype(np.float64)
    else:
        raise BiologyError(f"FCS $DATATYPE {kind} is not supported")
    if values.size < events * count:
        raise BiologyError("the DATA segment is shorter than $TOT x $PAR: the file is truncated")
    data = values.reshape(events, count).astype(np.float64)
    if kind == "I":
        for i in range(count):
            span = int(float(text.get(f"$P{i + 1}R", 0) or 0))
            if span > 0 and span & (span - 1) == 0:
                data[:, i] = np.mod(data[:, i], span)
    notes = []
    if any(key in text for key in ("$SPILLOVER", "SPILL", "$SPILL")):
        notes.append("the file carries a spillover matrix (compensation available on request)")
    return FcsFile(version, text, names, labels, data, notes)


def spillover(fcs: FcsFile) -> tuple[list[str], np.ndarray] | None:
    raw = fcs.text.get("$SPILLOVER") or fcs.text.get("SPILL") or fcs.text.get("$SPILL")
    if not raw:
        return None
    parts = [p.strip() for p in raw.split(",")]
    n = int(parts[0])
    channels = parts[1:1 + n]
    matrix = np.asarray([float(v) for v in parts[1 + n:1 + n + n * n]]).reshape(n, n)
    return channels, matrix


def compensate(fcs: FcsFile) -> FcsFile:
    found = spillover(fcs)
    if found is None:
        raise BiologyError("no spillover matrix in this file")
    channels, matrix = found
    indices = [fcs.channel(c) for c in channels]
    data = fcs.data.copy()
    data[:, indices] = data[:, indices] @ np.linalg.inv(matrix)
    return FcsFile(fcs.version, fcs.text, fcs.names, fcs.labels, data, fcs.notes + ["compensated with $SPILLOVER"])


def describe(fcs: FcsFile) -> Report:
    report = Report()
    text = fcs.text
    report.lines.append(f"{fcs.version}: {fcs.data.shape[0]} events x {fcs.data.shape[1]} parameters; cytometer "
                        f"{text.get('$CYT', '?')}, date {text.get('$DATE', '?')}, data type {text.get('$DATATYPE', '?')}")
    for index, (name, label) in enumerate(zip(fcs.names, fcs.labels)):
        column = fcs.data[:, index]
        report.rows.append({"channel": name, "label": label, "min": float(column.min()) if column.size else 0,
                            "median": float(np.median(column)) if column.size else 0,
                            "max": float(column.max()) if column.size else 0})
        report.lines.append(f"- {name}" + (f" ({label})" if label else "")
                            + (f": median {np.median(column):.4g}, range {column.min():.4g} to {column.max():.4g}"
                               if column.size else ""))
    report.lines += [f"Note: {note}" for note in fcs.notes]
    return report


def apply_gates(fcs: FcsFile, gates: list[dict]) -> tuple[Report, np.ndarray]:
    """gates: [{"name": "cells", "channel": "FSC-A", "min": 5e4, "max": 2.5e5, "channel_y": ..., "min_y": ...}]."""
    total = fcs.data.shape[0]
    mask = np.ones(total, dtype=bool)
    report = Report()
    report.lines.append(f"Sequential gating on {total} events:")
    parent = total
    for number, gate in enumerate(gates, 1):
        name = str(gate.get("name") or f"gate {number}")
        gate_mask = np.ones(total, dtype=bool)
        described = []
        for suffix in ("", "_y"):
            channel = gate.get(f"channel{suffix}")
            if not channel:
                continue
            column = fcs.data[:, fcs.channel(channel)]
            low, high = gate.get(f"min{suffix}"), gate.get(f"max{suffix}")
            if low not in (None, ""):
                gate_mask &= column >= float(low)
            if high not in (None, ""):
                gate_mask &= column <= float(high)
            described.append(f"{channel} in [{low if low not in (None, '') else '-inf'}, "
                             f"{high if high not in (None, '') else '+inf'}]")
        if not described:
            raise BiologyError(f"{name}: a gate needs a channel and min and / or max")
        mask &= gate_mask
        count = int(mask.sum())
        report.lines.append(f"{number}. {name} ({'; '.join(described)}): {count} events = "
                            f"{100 * count / parent if parent else 0:.2f} % of parent, {100 * count / total:.2f} % "
                            "of all")
        report.rows.append({"gate": name, "events": count, "pct_parent": 100 * count / parent if parent else 0,
                            "pct_total": 100 * count / total if total else 0})
        parent = count
    if parent:
        report.lines.append("Medians of the final population: " + ", ".join(
            f"{n} {np.median(fcs.data[mask, i]):.4g}" for i, n in enumerate(fcs.names)))
    return report, mask


def write_fcs(path: Path, names: list[str], data: np.ndarray, labels: list[str] | None = None,
              extra: dict[str, str] | None = None) -> None:
    """FCS 3.1, float32, little endian (never overwrites: the caller gives a new path)."""
    data = np.asarray(data, dtype="<f4")
    events, count = data.shape
    keys = {"$BEGINANALYSIS": "0", "$ENDANALYSIS": "0", "$BEGINSTEXT": "0", "$ENDSTEXT": "0",
            "$BYTEORD": "1,2,3,4", "$DATATYPE": "F", "$MODE": "L", "$NEXTDATA": "0", "$PAR": str(count),
            "$TOT": str(events)}
    for i, name in enumerate(names, 1):
        keys[f"$P{i}N"] = name
        keys[f"$P{i}B"] = "32"
        keys[f"$P{i}E"] = "0,0"
        keys[f"$P{i}R"] = str(int(max(1.0, float(np.nanmax(data[:, i - 1])) if events else 1.0)) + 1)
        if labels and i <= len(labels) and labels[i - 1]:
            keys[f"$P{i}S"] = labels[i - 1]
    for key, value in (extra or {}).items():
        keys[key.upper()] = str(value)
    body = data.tobytes()

    def text_segment(begin_data: int, end_data: int) -> bytes:
        keys["$BEGINDATA"], keys["$ENDDATA"] = str(begin_data), str(end_data)
        return ("|" + "".join(f"{k.replace('|', '||')}|{str(v).replace('|', '||')}|" for k, v in keys.items())
                ).encode("utf-8")

    text_start = 58
    begin = text_start + len(text_segment(0, 0))
    for _ in range(10):                                         # the offsets' digits change the TEXT length
        segment = text_segment(begin, begin + len(body) - 1)
        if text_start + len(segment) == begin:
            break
        begin = text_start + len(segment)
    else:
        raise BiologyError("internal error while laying out the FCS file")
    end_text, data_begin, data_end = begin - 1, begin, begin + len(body) - 1
    small = data_end <= 99_999_999
    header = b"FCS3.1    " + b"".join(f"{v:>8}".encode("ascii") for v in (
        text_start, end_text, data_begin if small else 0, data_end if small else 0, 0, 0))
    with Path(path).open("xb") as handle:
        handle.write(header + segment + body)


def safe_label(text: str) -> str:
    return re.sub(r"[^\w\-]+", "_", text)[:40]

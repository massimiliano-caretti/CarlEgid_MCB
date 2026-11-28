"""
SPICE: netlists, ngspice runs, raw results.

  parse_netlist      a .cir / .sp / .net / .spice netlist: elements, nodes, models, analyses, includes; checks
                     (no ground, a node with one connection, no analysis, elements with too few nodes)
  ngspice_command    the batch run (`ngspice -b -r result.raw -o log.txt netlist`); run by the tool in the sandbox
  read_raw           raw files of ngspice and LTspice, ASCII and binary (LTspice: UTF-16 header, float32 values with a
                     float64 time axis in transient runs, "double" flag for float64), several plots per file
  summarize          per vector: transient min / max / mean / RMS / final / frequency from crossings; AC gain in dB,
                     the -3 dB frequency and the phase there; operating point values
  read_asc           LTspice schematics (.asc): components, values, directives, net labels (the netlist itself is
                     exported by LTspice; its symbols' pin positions are in LTspice's library, not in the file)

Every number of a simulation comes from ngspice and these readers; the model only chooses the circuit and reads
the results.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from engine.domains.engineering.electronics import ElectronicsError
from engine.formats.common.budget import check_size

MAX_RAW_BYTES = 200_000_000
NODE_COUNTS = {"R": 2, "C": 2, "L": 2, "V": 2, "I": 2, "D": 2, "B": 2, "Q": 3, "J": 3, "M": 4, "E": 4, "G": 4,
               "F": 2, "H": 2, "S": 4, "W": 2, "T": 4, "U": 3, "O": 4, "Z": 3}
ANALYSES = (".tran", ".ac", ".dc", ".op", ".noise", ".tf", ".disto", ".pz", ".sens", ".four")
GROUND = {"0", "gnd", "GND", "Gnd"}


@dataclass
class Element:
    name: str
    kind: str
    nodes: list[str]
    value: str
    line: int


@dataclass
class Netlist:
    title: str
    elements: list[Element] = field(default_factory=list)
    analyses: list[str] = field(default_factory=list)
    models: list[str] = field(default_factory=list)
    subcircuits: list[str] = field(default_factory=list)
    includes: list[str] = field(default_factory=list)
    parameters: list[str] = field(default_factory=list)
    control: bool = False
    problems: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def nodes(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for element in self.elements:
            for node in element.nodes:
                counts[node] = counts.get(node, 0) + 1
        return counts

    def to_dict(self) -> dict:
        kinds: dict[str, int] = {}
        for element in self.elements:
            kinds[element.kind] = kinds.get(element.kind, 0) + 1
        return {"title": self.title, "elements": len(self.elements), "by_kind": kinds,
                "nodes": sorted(self.nodes()), "analyses": self.analyses, "models": self.models[:40],
                "subcircuits": self.subcircuits, "includes": self.includes, "control_block": self.control,
                "parts": [{"name": e.name, "nodes": e.nodes, "value": e.value} for e in self.elements[:200]],
                "problems": self.problems, "notes": self.notes}


def _logical_lines(text: str) -> list[tuple[int, str]]:
    lines: list[tuple[int, str]] = []
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.rstrip()
        if number > 1:
            line = re.split(r"\s;|\s\$\s", line)[0].rstrip()
        if not line.strip():
            continue
        if line.lstrip().startswith("+") and lines:
            lines[-1] = (lines[-1][0], lines[-1][1] + " " + line.lstrip()[1:].strip())
        else:
            lines.append((number, line))
    return lines


def parse_netlist(text: str) -> Netlist:
    lines = _logical_lines(text.replace("\r\n", "\n"))
    if not lines:
        raise ElectronicsError("empty netlist")
    netlist = Netlist(title=lines[0][1].strip() if not lines[0][1].lstrip().startswith(".") else "")
    body = lines[1:] if netlist.title else lines
    in_subckt = 0
    in_control = False
    for number, line in body:
        stripped = line.strip()
        if stripped.startswith("*"):
            continue
        lower = stripped.lower()
        if lower.startswith(".control"):
            netlist.control, in_control = True, True
            continue
        if lower.startswith(".endc"):
            in_control = False
            continue
        if in_control:
            continue
        if lower.startswith(".subckt"):
            in_subckt += 1
            parts = stripped.split()
            if len(parts) > 1:
                netlist.subcircuits.append(parts[1])
            continue
        if lower.startswith(".ends"):
            in_subckt = max(0, in_subckt - 1)
            continue
        if in_subckt:
            continue
        if lower.startswith("."):
            word = lower.split()[0]
            if word in ANALYSES:
                netlist.analyses.append(stripped)
            elif word == ".model":
                netlist.models.append(" ".join(stripped.split()[1:3]))
            elif word in (".include", ".inc", ".lib"):
                netlist.includes.append(" ".join(stripped.split()[1:]).strip("'\""))
            elif word == ".param":
                netlist.parameters.append(stripped[6:].strip())
            elif word == ".end":
                break
            continue
        tokens = stripped.split()
        kind = tokens[0][0].upper()
        if kind == "K":                             # coupled inductors: no nodes
            netlist.elements.append(Element(tokens[0], kind, [], " ".join(tokens[1:]), number))
            continue
        if kind == "X":
            positional = [t for t in tokens[1:] if "=" not in t]
            if len(positional) < 2:
                netlist.problems.append(f"line {number}: subcircuit call without nodes / name")
                continue
            netlist.elements.append(Element(tokens[0], kind, positional[:-1], positional[-1], number))
            continue
        count = NODE_COUNTS.get(kind)
        if count is None:
            netlist.problems.append(f"line {number}: unknown element {tokens[0]!r}")
            continue
        if len(tokens) < count + 1:
            netlist.problems.append(f"line {number}: {tokens[0]} needs {count} nodes")
            continue
        netlist.elements.append(Element(tokens[0], kind, tokens[1:count + 1], " ".join(tokens[count + 1:]), number))
    nodes = netlist.nodes()
    if netlist.elements and not GROUND & set(nodes):
        netlist.problems.append("no ground node (0): every SPICE circuit needs one")
    for node, count in sorted(nodes.items()):
        if count == 1 and node not in GROUND:
            netlist.problems.append(f"node {node} has only one connection (floating)")
    if not netlist.analyses and not netlist.control:
        netlist.notes.append("no analysis (.tran / .ac / .dc / .op): add one before simulating")
    names = [e.name.upper() for e in netlist.elements]
    duplicates = sorted({n for n in names if names.count(n) > 1})
    if duplicates:
        netlist.problems.append("duplicate element names: " + ", ".join(duplicates))
    return netlist


def ngspice_command(ngspice: str, netlist: Path, raw: Path, log: Path) -> list[str]:
    return [ngspice, "-b", "-r", str(raw), "-o", str(log), str(netlist)]


# --------------------------------------------------------------------------- #
# Raw files
# --------------------------------------------------------------------------- #

@dataclass
class Plot:
    name: str
    flags: str
    variables: list[tuple[str, str]]          # (name, type)
    data: np.ndarray                           # (points, variables), float or complex

    @property
    def complex(self) -> bool:
        return np.iscomplexobj(self.data)

    def vector(self, name: str) -> np.ndarray:
        wanted = name.lower()
        for index, (variable, _kind) in enumerate(self.variables):
            if variable.lower() == wanted:
                return self.data[:, index]
        raise ElectronicsError(f"no vector {name!r}: " + ", ".join(v for v, _ in self.variables))


def _decode_header(blob: bytes) -> tuple[str, int, bool]:
    """(header text, offset of the data, utf16) — LTspice writes UTF-16LE headers."""
    utf16 = len(blob) > 4 and blob[1] == 0 and blob[3] == 0
    if utf16:
        for marker in ("Binary:\n", "Values:\n"):
            encoded = marker.encode("utf-16-le")
            index = blob.find(encoded)
            if index >= 0:
                return blob[:index + len(encoded)].decode("utf-16-le", "replace"), index + len(encoded), True
        raise ElectronicsError("raw file without data")
    for marker in (b"Binary:\n", b"Values:\n", b"Binary:\r\n", b"Values:\r\n"):
        index = blob.find(marker)
        if index >= 0:
            return blob[:index + len(marker)].decode("latin-1"), index + len(marker), False
    raise ElectronicsError("not a SPICE raw file (no Values: / Binary: section)")


def read_raw(path: Path) -> list[Plot]:
    """Every plot of an ngspice or LTspice raw file."""
    check_size(path, MAX_RAW_BYTES, ElectronicsError, "raw file too large to read here (over 200 MB)")
    blob = path.read_bytes()
    plots: list[Plot] = []
    offset = 0
    while offset < len(blob) - 16 and len(plots) < 20:
        header, data_start, utf16 = _decode_header(blob[offset:])
        data_start += offset
        fields: dict[str, str] = {}
        variables: list[tuple[str, str]] = []
        in_variables = False
        for line in header.splitlines():
            if line.startswith("Variables:"):
                in_variables = True
                continue
            if line.startswith(("Values:", "Binary:")):
                break
            if in_variables and line.strip():
                parts = line.split()
                if len(parts) >= 3 and parts[0].isdigit():
                    variables.append((parts[1], parts[2]))
                    continue
                in_variables = False
            if ":" in line and not in_variables:
                key, _, value = line.partition(":")
                fields[key.strip().lower()] = value.strip()
        count = int(fields.get("no. variables", len(variables)) or 0)
        points = int(fields.get("no. points", 0) or 0)
        flags = fields.get("flags", "real").lower()
        if not variables or count != len(variables):
            raise ElectronicsError("raw file: the variable list does not match 'No. Variables'")
        is_complex = "complex" in flags
        binary = header.rstrip().endswith("Binary:")
        if binary:
            ltspice = utf16 or "ltspice" in fields.get("command", "").lower()
            data, used = _binary(blob, data_start, count, points, is_complex, ltspice and "double" not in flags
                                 and not is_complex)
        else:
            text_start = data_start
            data, used = _ascii(blob, text_start, count, points, is_complex, utf16)
        if np.isrealobj(data) and fields.get("plotname", "").lower().startswith("transient"):
            data[:, 0] = np.abs(data[:, 0])        # LTspice flags compressed points with a negative time
        plots.append(Plot(fields.get("plotname", ""), flags, variables, data))
        offset = data_start + used
        while offset < len(blob) and blob[offset:offset + 1] in (b"\n", b"\r", b" ", b"\x00"):
            offset += 1
        if offset >= len(blob) or not blob[offset:].lstrip()[:6].lower().startswith((b"title", b"t\x00i\x00")):
            break
    return plots


def _binary(blob: bytes, start: int, count: int, points: int, is_complex: bool, float32_values: bool):
    if is_complex:
        size = points * count * 16
        if start + size > len(blob):
            raise ElectronicsError("raw file truncated")
        raw = np.frombuffer(blob, dtype="<f8", count=points * count * 2, offset=start)
        data = raw.reshape(points, count, 2)
        return data[:, :, 0] + 1j * data[:, :, 1], size
    if float32_values:                                  # LTspice transient: float64 time, float32 values
        record = np.dtype([("time", "<f8"), ("values", "<f4", (count - 1,))])
        size = points * record.itemsize
        if start + size > len(blob):
            raise ElectronicsError("raw file truncated")
        rows = np.frombuffer(blob, dtype=record, count=points, offset=start)       # vectorised: no Python loop
        return np.column_stack([rows["time"], rows["values"].reshape(points, count - 1).astype(float)]), size
    size = points * count * 8
    if start + size > len(blob):
        raise ElectronicsError("raw file truncated")
    return np.frombuffer(blob, dtype="<f8", count=points * count, offset=start).reshape(points, count).copy(), size


def _ascii(blob: bytes, start: int, count: int, points: int, is_complex: bool, utf16: bool):
    text = blob[start:].decode("utf-16-le" if utf16 else "latin-1", "replace")
    values: list = []
    consumed = 0
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        if stripped.lower().startswith("title:") or stripped.lower().startswith("plotname:"):
            break
        consumed += len(line)
        if not stripped:
            continue
        parts = stripped.split()
        token = parts[-1]
        if is_complex:
            real, _, imag = token.partition(",")
            values.append(complex(float(real), float(imag or 0)))
        else:
            values.append(float(token))
        if len(values) >= points * count:
            break
    if len(values) < points * count:
        raise ElectronicsError("raw file truncated")
    data = np.asarray(values[: points * count], dtype=complex if is_complex else float).reshape(points, count)
    used = len(text[:consumed].encode("utf-16-le" if utf16 else "latin-1"))
    return data, used


# --------------------------------------------------------------------------- #
# Summaries
# --------------------------------------------------------------------------- #

def _r(value: float, digits: int = 5) -> float:
    return float(f"{value:.{digits}g}") if math.isfinite(value) else value


def _frequency(time: np.ndarray, signal: np.ndarray) -> float | None:
    """From rising crossings of the mean (oscillators, PWM): None when fewer than 3 crossings."""
    if len(signal) < 8 or np.ptp(signal) < 1e-9:
        return None
    centred = signal - (signal.max() + signal.min()) / 2
    rising = np.where((centred[:-1] < 0) & (centred[1:] >= 0))[0]
    if len(rising) < 3:
        return None
    fractions = -centred[rising] / (centred[rising + 1] - centred[rising])
    times = time[rising] + fractions * (time[rising + 1] - time[rising])
    period = float(np.mean(np.diff(times)))
    return _r(1 / period) if period > 0 else None


def summarize(plot: Plot, vectors: list[str] | None = None) -> dict:
    names = [name for name, _kind in plot.variables]
    chosen = [n for n in names[1:] if not vectors or n.lower() in {v.lower() for v in vectors}]
    if vectors and not chosen:
        raise ElectronicsError("none of the requested vectors: " + ", ".join(names[1:40]))
    summary: dict = {"plot": plot.name, "points": int(plot.data.shape[0]), "axis": names[0], "vectors": {}}
    axis = plot.data[:, 0]
    if plot.complex:
        frequency = np.real(axis)
        summary["frequency_range_hz"] = [_r(float(frequency.min())), _r(float(frequency.max()))]
        for name in chosen[:12]:
            values = plot.vector(name)
            magnitude = np.abs(values)
            db = 20 * np.log10(np.maximum(magnitude, 1e-30))
            phase = np.degrees(np.unwrap(np.angle(values)))
            reference = float(db[0])
            peak_index = int(np.argmax(db))
            row = {"gain_db_at_start": _r(reference), "peak_db": _r(float(db[peak_index])),
                   "peak_at_hz": _r(float(frequency[peak_index])), "gain_db_at_end": _r(float(db[-1]))}
            below = np.where(db < db[peak_index] - 3.0)[0]
            above_peak = below[below > peak_index]
            under_peak = below[below < peak_index]
            if len(above_peak):
                i = int(above_peak[0])
                row["upper_minus_3db_hz"] = _r(_interpolate_log(frequency, db, i, float(db[peak_index]) - 3))
                row["phase_deg_near_cutoff"] = _r(float(phase[i]))
            if len(under_peak):
                i = int(under_peak[-1]) + 1
                row["lower_minus_3db_hz"] = _r(_interpolate_log(frequency, db, i, float(db[peak_index]) - 3))
            summary["vectors"][name] = row
        return summary
    summary["axis_range"] = [_r(float(axis.min())), _r(float(axis.max()))]
    if plot.data.shape[0] == 1:
        summary["operating_point"] = {name: _r(float(plot.vector(name)[0])) for name in chosen[:80]}
        return summary
    for name in chosen[:12]:
        values = plot.vector(name).astype(float)
        row = {"min": _r(float(values.min())), "max": _r(float(values.max())),
               "mean": _r(float(np.mean(values))), "rms": _r(float(np.sqrt(np.mean(values ** 2)))),
               "final": _r(float(values[-1])), "peak_to_peak": _r(float(np.ptp(values)))}
        if names[0].lower() == "time":
            frequency = _frequency(axis, values)
            if frequency:
                row["frequency_hz"] = frequency
        summary["vectors"][name] = row
    return summary


def _interpolate_log(frequency: np.ndarray, db: np.ndarray, index: int, level: float) -> float:
    if index <= 0:
        return float(frequency[0])
    f1, f2 = math.log10(max(frequency[index - 1], 1e-30)), math.log10(max(frequency[index], 1e-30))
    d1, d2 = float(db[index - 1]), float(db[index])
    if d2 == d1:
        return float(frequency[index])
    return 10 ** (f1 + (level - d1) * (f2 - f1) / (d2 - d1))


def series_for_plot(plot: Plot, vectors: list[str] | None = None, limit: int = 6) -> dict:
    """{"x": [...], "series": [(name, ys)], "log_x", "x_label", "y_label"} for plot.py (magnitude in dB for AC)."""
    names = [name for name, _ in plot.variables]
    chosen = [n for n in names[1:] if not vectors or n.lower() in {v.lower() for v in vectors}]
    if not vectors:
        voltages = [n for n, kind in plot.variables[1:] if kind.lower() == "voltage"]
        chosen = voltages or chosen
    chosen = chosen[:limit]
    x = np.real(plot.data[:, 0]).astype(float)
    if plot.complex:
        series = [(n, 20 * np.log10(np.maximum(np.abs(plot.vector(n)), 1e-30))) for n in chosen]
        phases = [(n, np.degrees(np.unwrap(np.angle(plot.vector(n))))) for n in chosen]
        return {"x": x, "series": series, "phase": phases, "log_x": True, "x_label": "frequency (Hz)",
                "y_label": "gain (dB)"}
    unit = {"time": "time (s)", "frequency": "frequency (Hz)"}.get(names[0].lower(), names[0])
    return {"x": x, "series": [(n, plot.vector(n).astype(float)) for n in chosen], "log_x": False, "x_label": unit,
            "y_label": "value (V / A)"}


# --------------------------------------------------------------------------- #
# LTspice schematics
# --------------------------------------------------------------------------- #

def _asc_text(blob: bytes) -> str:
    if blob[:2] == b"\xff\xfe" or (len(blob) > 3 and blob[1] == 0 and blob[3] == 0):
        return blob.decode("utf-16-le", "replace").lstrip("﻿")
    try:
        return blob.decode("utf-8")
    except UnicodeDecodeError:
        return blob.decode("latin-1")


def read_asc(path: Path) -> dict:
    text = _asc_text(path.read_bytes())
    if not text.lstrip().startswith("Version"):
        raise ElectronicsError(f"{path.name} is not an LTspice schematic (.asc starts with 'Version')")
    components: list[dict] = []
    directives, labels, wires = [], [], 0
    current: dict | None = None
    for line in text.splitlines():
        parts = line.split(maxsplit=1)
        if not parts:
            continue
        word, rest = parts[0], parts[1] if len(parts) > 1 else ""
        if word == "SYMBOL":
            current = {"symbol": rest.split()[0] if rest else "", "name": "", "value": ""}
            components.append(current)
        elif word == "SYMATTR" and current is not None:
            key, _, value = rest.partition(" ")
            if key == "InstName":
                current["name"] = value
            elif key in ("Value", "Value2", "SpiceLine", "SpiceModel"):
                current[key.lower() if key != "Value" else "value"] = value
        elif word == "TEXT" and "!" in rest:
            directives.append(rest.split("!", 1)[1].replace("\\n", "\n").strip())
        elif word == "FLAG":
            flag = rest.split()
            if len(flag) >= 3:
                labels.append(flag[2])
        elif word == "WIRE":
            wires += 1
    analyses = [d for d in directives if d.lower().startswith(ANALYSES)]
    result = {"file": path.name, "components": components[:300], "directives": directives[:50],
              "analyses": analyses, "net_labels": sorted(set(labels)), "wires": wires,
              "has_ground": "0" in labels,
              "note": "the netlist is not in the .asc (pin positions live in LTspice's symbol library): export it "
                      "from LTspice (View > SPICE Netlist, saved as .net) to simulate it here with ngspice"}
    if "0" not in labels:
        result["problem"] = "no ground flag (0)"
    return result

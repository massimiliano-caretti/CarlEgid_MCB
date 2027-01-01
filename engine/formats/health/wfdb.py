"""
WFDB records (PhysioNet: MIT-BIH, PTB-XL, MIMIC waveforms...): the .hea header, the .dat signal files and the MIT
annotation files (.atr, .qrs, .ecg...), pure Python + NumPy.

Header: a record line "name[/segments] nsig [fs[/counter][(base)] [nsamp [time [date]]]]" (fs defaults to 250), then
one line per signal "file format[xspf][:skew][+offset] [gain[(baseline)][/units] [resolution [adczero [initial
[checksum [blocksize [description]]]]]]]" and "#" comment lines. Physical value = (digital - baseline) / gain
(gain 0 or missing = 200 per mV, baseline defaults to adczero). Signals sharing a file are interleaved frame by
frame (each frame holds `spf` samples of every signal of the file, in order).

Formats read: 16 (int16 LE), 61 (int16 BE), 80 (8-bit offset binary), 160 (uint16 offset binary), 212 (two 12-bit
samples in 3 bytes), 24 (int24 LE), 32 (int32 LE), 8 (8-bit first differences, read whole). The -32768 sample of 16
/ 61 (and the matching invalid value of the others) is "no data" (NaN). Formats 310 / 311 and multi-segment records
are reported, not read. Annotations: 16-bit words (6-bit code, 10-bit time step) with SKIP / NUM / SUB / CHN / AUX;
beats counted per symbol, rhythm and comment texts kept.

Files are memory-mapped and decoded per window; a header naming a file outside the record's folder is refused.
"""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np

from engine.formats.health.signals import Annotation, Channel, Recording, SignalError, looks_like_ecg
from engine.formats.common.budget import check_size

MAX_HEADER_BYTES = 1 << 20
MAX_SIGNALS = 4096
MAX_ANNOTATIONS = 200_000
ANNOTATION_SUFFIXES = (".atr", ".qrs", ".ecg", ".ari", ".pu", ".pu0", ".pu1", ".wqrs", ".sqrs", ".gqrs")
BYTES_PER_SAMPLE = {16: 2, 61: 2, 80: 1, 160: 2, 24: 3, 32: 4, 8: 1}
INVALID = {16: -32768, 61: -32768, 80: -128, 160: -32768, 212: -2048, 24: -(1 << 23), 32: -(1 << 31)}
# MIT annotation codes -> symbol (wfdb ecgcodes.h); the meaning of the beat symbols in BEAT_MEANINGS
SYMBOLS = {1: "N", 2: "L", 3: "R", 4: "a", 5: "V", 6: "F", 7: "J", 8: "A", 9: "S", 10: "E", 11: "j", 12: "/",
           13: "Q", 14: "~", 16: "|", 18: "s", 19: "T", 20: "*", 21: "D", 22: '"', 23: "=", 24: "p", 25: "B",
           26: "^", 27: "t", 28: "+", 29: "u", 30: "?", 31: "!", 32: "[", 33: "]", 34: "e", 35: "n", 36: "@",
           37: "x", 38: "f", 39: "(", 40: ")", 41: "r"}
BEAT_MEANINGS = {"N": "normal beat", "L": "left bundle branch block beat", "R": "right bundle branch block beat",
                 "a": "aberrated atrial premature beat", "V": "premature ventricular contraction",
                 "F": "fusion of ventricular and normal beat", "J": "nodal (junctional) premature beat",
                 "A": "atrial premature beat", "S": "supraventricular premature beat",
                 "E": "ventricular escape beat", "j": "nodal (junctional) escape beat", "/": "paced beat",
                 "Q": "unclassifiable beat", "f": "fusion of paced and normal beat", "e": "atrial escape beat",
                 "n": "supraventricular escape beat", "B": "bundle branch block beat (unspecified)",
                 "r": "R-on-T premature ventricular contraction"}
NON_BEATS = {"~": "signal quality change", "|": "isolated QRS-like artifact", "+": "rhythm change",
             "s": "ST change", "T": "T-wave change", '"': "comment", "!": "ventricular flutter wave",
             "[": "start of ventricular flutter/fibrillation", "]": "end of ventricular flutter/fibrillation",
             "x": "non-conducted P-wave", "p": "P-wave peak", "t": "T-wave peak", "u": "U-wave peak",
             "(": "waveform onset", ")": "waveform end", "^": "non-conducted pacer spike", "=": "measurement",
             "*": "systole", "D": "diastole", "@": "link", "?": "learning"}
SENSITIVE_COMMENT = re.compile(r"\b(name|patient|mrn|id|birth|dob|born|address|phone|ssn)\b", re.IGNORECASE)


def is_wfdb_header(path: Path) -> bool:
    return Path(path).suffix.lower() == ".hea"


def _header_path(path: Path) -> Path:
    path = Path(path)
    if path.suffix.lower() == ".hea":
        return path
    candidate = path.with_suffix(".hea")
    if candidate.is_file():
        return candidate
    raise SignalError(f"no WFDB header {candidate.name} next to {path.name}")


def _parse_header(text: str) -> tuple[dict, list[dict], list[str]]:
    lines = [line.strip() for line in text.splitlines()]
    comments = [line[1:].strip() for line in lines if line.startswith("#")]
    body = [line for line in lines if line and not line.startswith("#")]
    if not body:
        raise SignalError("empty WFDB header")
    parts = body[0].split()
    if len(parts) < 2:
        raise SignalError("WFDB record line incomplete")
    record = {"name": parts[0], "segments": 0}
    if "/" in parts[0]:
        record["name"], segments = parts[0].split("/", 1)
        record["segments"] = int(segments) if segments.isdigit() else 1
    try:
        record["nsig"] = int(parts[1])
    except ValueError:
        raise SignalError("WFDB record line: the number of signals is not a number") from None
    fs_text = parts[2] if len(parts) > 2 else "250"
    found = re.match(r"([\d.eE+-]+)", fs_text)
    record["fs"] = float(found.group(1)) if found else 250.0
    record["nsamp"] = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 0
    record["time"] = parts[4] if len(parts) > 4 else ""
    record["date"] = parts[5] if len(parts) > 5 else ""
    if not 0 <= record["nsig"] <= MAX_SIGNALS:
        raise SignalError(f"WFDB header: {record['nsig']} signals")
    signals = []
    for line in body[1:1 + record["nsig"]] if not record["segments"] else []:
        fields = line.split()
        if len(fields) < 2:
            raise SignalError(f"WFDB signal line incomplete: {line[:80]}")
        found = re.match(r"(\d+)(?:x(\d+))?(?::(-?\d+))?(?:\+(\d+))?$", fields[1])
        if not found:
            raise SignalError(f"WFDB signal format not understood: {fields[1]}")
        if found.group(2) is not None and int(found.group(2)) < 1:
            raise SignalError(f"WFDB signal line: {fields[1]} has zero samples per frame")
        signal = {"file": fields[0], "format": int(found.group(1)), "spf": int(found.group(2) or 1),
                  "skew": int(found.group(3) or 0), "offset": int(found.group(4) or 0),
                  "gain": 200.0, "baseline": None, "units": "mV", "adczero": 0, "description": ""}
        if len(fields) > 2:
            gain = re.match(r"([\d.eE+-]+)(?:\((-?\d+)\))?(?:/(\S+))?$", fields[2])
            if gain:
                signal["gain"] = float(gain.group(1)) or 200.0
                if gain.group(2) is not None:
                    signal["baseline"] = int(gain.group(2))
                if gain.group(3):
                    signal["units"] = gain.group(3)
        if len(fields) > 4 and re.match(r"-?\d+$", fields[4]):
            signal["adczero"] = int(fields[4])
        if len(fields) > 5 and re.match(r"-?\d+$", fields[5]):
            signal["initial"] = int(fields[5])
        if len(fields) > 8:
            signal["description"] = " ".join(fields[8:])
        if signal["baseline"] is None:
            signal["baseline"] = signal["adczero"]
        signals.append(signal)
    return record, signals, comments


class _SignalFile:
    """One .dat file: frames of `frame` samples, decoded per window."""

    def __init__(self, path: Path, fmt: int, frame: int, offset: int):
        self.path, self.fmt, self.frame, self.offset = path, fmt, frame, offset
        size = max(0, path.stat().st_size - offset)
        if fmt == 212:
            self.total = (size // 3) * 2
        elif fmt in BYTES_PER_SAMPLE:
            self.total = size // BYTES_PER_SAMPLE[fmt]
        else:
            raise SignalError(f"WFDB signal format {fmt} is not supported (16, 61, 80, 160, 212, 24, 32, 8 are)")
        self.frames = self.total // frame if frame else 0
        self.raw = np.memmap(path, dtype=np.uint8, mode="r", offset=offset) if size else np.zeros(0, np.uint8)
        self._diff: np.ndarray | None = None

    def samples(self, first: int, last: int) -> np.ndarray:
        """Flat samples [first, last) as int64 with the invalid value kept."""
        first, last = max(0, first), min(self.total, last)
        if last <= first:
            return np.zeros(0, np.int64)
        fmt = self.fmt
        if fmt == 212:
            pair0, pair1 = first // 2, (last + 1) // 2
            raw = np.asarray(self.raw[pair0 * 3:pair1 * 3]).reshape(-1, 3).astype(np.int64)
            out = np.empty(raw.shape[0] * 2, np.int64)
            out[0::2] = raw[:, 0] | ((raw[:, 1] & 0x0F) << 8)
            out[1::2] = raw[:, 2] | ((raw[:, 1] & 0xF0) << 4)
            out = np.where(out >= 2048, out - 4096, out)
            return out[first - pair0 * 2:last - pair0 * 2]
        width = BYTES_PER_SAMPLE[fmt]
        raw = np.asarray(self.raw[first * width:last * width])
        if fmt == 16:
            return raw.view("<i2").astype(np.int64)
        if fmt == 61:
            return raw.view(">i2").astype(np.int64)
        if fmt == 80:
            return raw.astype(np.int64) - 128
        if fmt == 160:
            return raw.view("<u2").astype(np.int64) - 32768
        if fmt == 32:
            return raw.view("<i4").astype(np.int64)
        if fmt == 24:
            r = raw.reshape(-1, 3).astype(np.int64)
            values = r[:, 0] | (r[:, 1] << 8) | (r[:, 2] << 16)
            return np.where(values >= 1 << 23, values - (1 << 24), values)
        # format 8: first differences (int8), the running sum per signal is needed: decoded whole once
        if self._diff is None:
            self._diff = np.asarray(self.raw).view(np.int8).astype(np.int64)
        return self._diff[first:last]


def read_wfdb(path: Path, annotator: str = "") -> Recording:
    header = _header_path(path)
    check_size(header, MAX_HEADER_BYTES, SignalError, "WFDB header too large")
    record, signals, comments = _parse_header(header.read_text(encoding="latin-1"))
    if record["segments"]:
        raise SignalError(f"multi-segment WFDB record ({record['segments']} segments): open one segment's .hea")
    folder = header.parent.resolve()
    files: dict[str, _SignalFile] = {}
    layout = []                                   # per signal: (file, column offset in the frame, spf)
    groups: dict[str, list[dict]] = {}
    for signal in signals:
        groups.setdefault(signal["file"], []).append(signal)
    notes = []
    for name, members in groups.items():
        if name == "~":
            continue
        target = (folder / name).resolve()
        if target.parent != folder and folder not in target.parents:
            raise SignalError(f"the header names a signal file outside the record's folder: {name}")
        if not target.is_file():
            raise SignalError(f"signal file {name} not found next to {header.name}")
        if len({m["format"] for m in members}) > 1:
            raise SignalError(f"{name}: signals of different formats in one file are not supported")
        frame = sum(m["spf"] for m in members)
        files[name] = _SignalFile(target, members[0]["format"], frame, members[0]["offset"])
    columns: dict[str, int] = {}
    for signal in signals:
        if signal["file"] == "~":
            layout.append(None)
            continue
        column = columns.get(signal["file"], 0)
        layout.append((files[signal["file"]], column, signal["spf"]))
        columns[signal["file"]] = column + signal["spf"]
    if any(s["skew"] for s in signals):
        notes.append("Some signals have a skew in the header: it is not applied.")
    frames_available = min((f.frames for f in files.values()), default=0)
    nsamp = record["nsamp"] or frames_available
    if record["nsamp"] and frames_available < record["nsamp"]:
        notes.append(f"The header announces {record['nsamp']} samples, the files hold {frames_available} (truncated).")
        nsamp = frames_available
    fs = record["fs"]
    channels = []
    for signal, place in zip(signals, layout):
        spf = signal["spf"]
        name = signal["description"] or f"signal {len(channels) + 1}"
        channels.append(Channel(name=name, unit=signal["units"], fs=fs * spf, samples=nsamp * spf if place else 0,
                                transducer=f"format {signal['format']}"))

    def read(index: int, start: int, length: int) -> np.ndarray:
        place = layout[index]
        if place is None or length <= 0:
            return np.zeros(0)
        handle, column, spf = place
        signal = signals[index]
        f0, f1 = start // spf, min(nsamp, (start + length - 1) // spf + 1)
        flat = handle.samples(f0 * handle.frame, f1 * handle.frame).reshape(-1, handle.frame)
        values = flat[:, column:column + spf].reshape(-1)
        if handle.fmt == 8:
            full = handle.samples(0, nsamp * handle.frame).reshape(-1, handle.frame)[:, column:column + spf]
            values = np.cumsum(full.reshape(-1)) + int(signal.get("initial", 0) or 0)
            values = values[f0 * spf:f1 * spf]
        values = values[start - f0 * spf:start - f0 * spf + length]
        physical = (values - signal["baseline"]) / signal["gain"]
        invalid = INVALID.get(handle.fmt)
        if invalid is not None:
            physical = np.where(values == invalid, np.nan, physical)
        return physical

    shown = []
    patient = []
    for line in comments:
        (patient if SENSITIVE_COMMENT.search(line) else shown).append(line)
    info = [("Record", record["name"]), ("Sampling", f"{fs:g} Hz"),
            ("Recorded", (f"{record['date'][-4:]} (day and month masked)" if re.search(r"\d{4}$", record["date"])
                          else "") + (f", start {record['time']}" if record["time"] else ""))]
    if shown:
        info.append(("Header comments", " | ".join(shown)[:600]))
    recording = Recording(format="WFDB", channels=channels, duration_s=nsamp / fs if fs else 0.0, read=read,
                          info=info, patient=[("comment", line) for line in patient], notes=notes)
    recording.ecg = looks_like_ecg(recording)
    annotation = _annotation_file(header, annotator)
    if annotation is not None:
        try:
            items, counts = read_annotations(annotation, fs)
            recording.annotations = items
            recording.annotation_counts = counts
            recording.info.append(("Annotation file", annotation.name))
            beats = [a.onset for a in items if a.text in BEAT_MEANINGS]
            if len(beats) >= 3:
                rr = np.diff(beats)
                rr = rr[rr > 0]
                if rr.size:
                    recording.info.append(("Annotated beats", f"{len(beats)}; mean RR interval {rr.mean():.3f} s "
                                           f"(about {60 / rr.mean():.0f} beats per minute from the annotations)"))
            recording.annotations = [a for a in items if a.text not in BEAT_MEANINGS]
            recording.markers = [a for a in items if a.text in BEAT_MEANINGS]
        except (SignalError, OSError) as exc:
            notes.append(f"Annotation file {annotation.name} not read: {exc}")
    return recording


def _annotation_file(header: Path, annotator: str) -> Path | None:
    stem = header.with_suffix("")
    names = [annotator] if annotator else [s.lstrip(".") for s in ANNOTATION_SUFFIXES]
    for name in names:
        candidate = Path(f"{stem}.{name.lstrip('.')}")
        if candidate.is_file() and candidate.parent == header.parent:
            return candidate
    return None


def read_annotations(path: Path, fs: float) -> tuple[list[Annotation], dict[str, int]]:
    """MIT-format annotations: (annotations with the beats' symbols as text, counts per symbol in words)."""
    data = Path(path).read_bytes()
    if len(data) % 2:
        data = data[:-1]
    words = np.frombuffer(data, dtype="<u2")
    items: list[Annotation] = []
    counts: dict[str, int] = {}
    time = 0
    position = 0
    channel = 0
    pending: Annotation | None = None
    while position < len(words):
        word = int(words[position])
        position += 1
        code, step = word >> 10, word & 0x3FF
        if code == 0 and step == 0:
            break
        if code == 59:                                   # SKIP: a 32-bit interval follows (high word first)
            if position + 2 > len(words):
                break
            time += (int(words[position]) << 16) | int(words[position + 1])
            if time >= 1 << 31:
                time -= 1 << 32
            position += 2
        elif code == 63:                                 # AUX: `step` bytes of text for the previous annotation
            length = step
            raw = words[position:position + (length + 1) // 2].tobytes()[:length]
            position += (length + 1) // 2
            text = raw.split(b"\x00")[0].decode("latin-1", errors="replace").strip()
            if pending is not None and text and pending.text not in BEAT_MEANINGS:
                pending.text = f"{pending.text}: {text}"          # e.g. "rhythm change: (AFIB"
        elif code == 62:                                 # CHN
            channel = step
        elif code in (60, 61):                           # NUM / SUB: not used here
            continue
        else:
            time += step
            symbol = SYMBOLS.get(code, f"code {code}")
            meaning = BEAT_MEANINGS.get(symbol) or NON_BEATS.get(symbol) or symbol
            counts[f"{symbol} ({meaning})"] = counts.get(f"{symbol} ({meaning})", 0) + 1
            if len(items) >= MAX_ANNOTATIONS:
                continue
            pending = Annotation(time / fs if fs else 0.0, None,
                                 symbol if symbol in BEAT_MEANINGS else NON_BEATS.get(symbol, symbol),
                                 f"signal {channel}" if channel else "")
            items.append(pending)
    return items, counts


def write_wfdb(folder: Path, name: str, signals: list[tuple[str, np.ndarray]], fs: float, fmt: int = 16,
               gain: float = 200.0, units: str = "mV", comments=(), date: str = "") -> Path:
    """A small WFDB writer (the tests build records with it): one interleaved .dat in format 16, 61, 80 or 212."""
    folder = Path(folder)
    digital = np.stack([np.round(np.asarray(v) * gain).astype(np.int64) for _, v in signals], 1)
    flat = digital.reshape(-1)
    if fmt == 16:
        raw = flat.astype("<i2").tobytes()
    elif fmt == 61:
        raw = flat.astype(">i2").tobytes()
    elif fmt == 80:
        raw = (np.clip(flat, -128, 127) + 128).astype(np.uint8).tobytes()
    elif fmt == 212:
        if flat.size % 2:
            flat = np.append(flat, 0)
        values = flat & 0xFFF
        a, b = values[0::2], values[1::2]
        raw = np.stack([a & 0xFF, ((a >> 8) & 0x0F) | ((b >> 4) & 0xF0), b & 0xFF], 1).astype(np.uint8).tobytes()
    else:
        raise ValueError(f"format {fmt} not written")
    (folder / f"{name}.dat").write_bytes(raw)
    lines = [f"{name} {len(signals)} {fs:g} {digital.shape[0]}" + (f" 00:00:00 {date}" if date else "")]
    for label, _ in signals:
        lines.append(f"{name}.dat {fmt} {gain:g}/{units} 12 0 0 0 0 {label}")
    lines += [f"# {c}" for c in comments]
    header = folder / f"{name}.hea"
    header.write_text("\n".join(lines) + "\n", encoding="ascii")
    return header


def write_annotations(path: Path, beats: list[tuple[int, int, str]]) -> Path:
    """MIT annotations from (sample, code, aux text) (tests)."""
    out = []
    last = 0
    for sample, code, aux in beats:
        step = sample - last
        if step > 1023:
            out += [59 << 10, (step >> 16) & 0xFFFF, step & 0xFFFF]
            step = 0
        out.append((code << 10) | step)
        last = sample
        if aux:
            raw = aux.encode("latin-1") + (b"\x00" if len(aux) % 2 else b"")
            out.append((63 << 10) | len(aux))
            out += list(np.frombuffer(raw, dtype="<u2"))
    out.append(0)
    Path(path).write_bytes(np.array(out, dtype="<u2").tobytes())
    return Path(path)

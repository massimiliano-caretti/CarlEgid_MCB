"""
EDF, EDF+ (continuous "EDF+C" and discontinuous "EDF+D") and BDF / BDF+ (BioSemi, 24-bit) reader, pure Python +
NumPy (EEG, sleep recordings, many physiological devices).

Layout: a 256-byte header (version, patient, recording, start date/time, header size, reserved = "EDF+C" / "EDF+D" /
"24BIT"..., number of data records, record duration, number of signals), then 256 bytes per signal (label,
transducer, physical dimension, physical min/max, digital min/max, prefiltering, samples per record), then the data
records: each holds, signal after signal, its samples per record as little-endian int16 (EDF) or int24 (BDF).
Physical value = (digital - digital_min) * (physical_max - physical_min) / (digital_max - digital_min) + physical_min.

EDF+ annotations: a signal labelled "EDF Annotations" ("BDF Annotations") holds Time-stamped Annotation Lists
(TAL): "+onset[\x15duration]\x14text\x14text\x14\x00". The first TAL of each record (empty text) is the record's
start time, used for EDF+D gaps. The patient field of EDF+ is "code sex birthdate name" (identifiers masked unless
asked); the recording field "Startdate dd-MMM-yyyy admincode technician equipment".

Reading is bounded: the data are memory-mapped and read per window (never loaded whole); a record count of -1
(still recording) or larger than the file is taken from the file size, and the header is checked for consistency.
"""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np

from engine.formats.health.signals import Annotation, Channel, Recording, SignalError, looks_like_ecg

HEADER_BYTES = 256
MAX_SIGNALS = 4096
MAX_ANNOTATIONS = 100_000
EDF_SUFFIXES = (".edf", ".bdf", ".rec")


def is_edf_file(path: Path) -> bool:
    path = Path(path)
    if path.suffix.lower() not in EDF_SUFFIXES:
        return False
    try:
        with open(path, "rb") as handle:
            head = handle.read(8)
    except OSError:
        return False
    return head == b"0       " or head == b"\xffBIOSEMI"


def _text(raw: bytes) -> str:
    return raw.decode("ascii", errors="replace").strip()


def _number(raw: bytes, what: str) -> float:
    text = _text(raw).replace(",", ".")
    try:
        return float(text)
    except ValueError:
        raise SignalError(f"EDF header: {what} is not a number ({text!r})") from None


def _patient_fields(text: str, plus: bool) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """(identifiers, shown facts) of the patient field."""
    parts = text.split()
    if plus and len(parts) >= 4:
        code, sex, birth, name = parts[0], parts[1], parts[2], " ".join(parts[3:])
        ids = [("code", "" if code == "X" else code), ("birth date", "" if birth == "X" else birth),
               ("name", "" if name == "X" else name.replace("_", " "))]
        shown = [("Sex", {"M": "male", "F": "female"}.get(sex.upper(), ""))]
        return ids, shown
    return ([("identification", text)] if text else []), []


def _recording_fields(text: str, plus: bool) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """(identifiers, shown facts) of the recording field: EDF+ shows the technician and the equipment (the start date
    and the hospital administration code stay out); a plain EDF field is free text that often holds the patient's
    or the hospital's codes and the full date, so it is an identifier (masked unless asked)."""
    parts = text.split()
    if plus and len(parts) >= 5 and parts[0] == "Startdate":
        technician = "" if parts[3] == "X" else parts[3].replace("_", " ")
        equipment = " ".join(p for p in parts[4:] if p != "X").replace("_", " ")
        return [], [("Technician", technician), ("Equipment", equipment)]
    return ([("recording identification", text)] if text else []), []


def parse_tals(raw: bytes) -> list[tuple[float, float | None, list[str]]]:
    """The TALs of one annotation signal block: (onset, duration, texts)."""
    out = []
    for tal in raw.split(b"\x00"):
        if not tal.strip(b"\x00"):
            continue
        pieces = tal.split(b"\x14")
        timing = pieces[0].decode("latin-1", errors="replace")
        onset_text, _, duration_text = timing.partition("\x15")
        try:
            onset = float(onset_text)
        except ValueError:
            continue
        duration = None
        if duration_text:
            try:
                duration = float(duration_text)
            except ValueError:
                duration = None
        texts = [p.decode("utf-8", errors="replace") for p in pieces[1:] if p]
        out.append((onset, duration, texts))
    return out


def read_edf(path: Path) -> Recording:
    path = Path(path)
    size = path.stat().st_size
    with open(path, "rb") as handle:
        header = handle.read(HEADER_BYTES)
        if len(header) < HEADER_BYTES:
            raise SignalError("not an EDF/BDF file: header too short")
        bdf = header[:8] == b"\xffBIOSEMI"
        if not bdf and header[:8] != b"0       ":
            raise SignalError("not an EDF/BDF file (the version field is wrong)")
        reserved = _text(header[192:236])
        plus = reserved.startswith(("EDF+", "BDF+"))
        discontinuous = reserved.startswith(("EDF+D", "BDF+D"))
        header_bytes = int(_number(header[184:192], "header size"))
        records = int(_number(header[236:244], "number of data records"))
        record_s = _number(header[244:252], "record duration")
        count = int(_number(header[252:256], "number of signals"))
        if not 0 < count <= MAX_SIGNALS or header_bytes != HEADER_BYTES * (count + 1):
            raise SignalError(f"EDF header inconsistent ({count} signals, header of {header_bytes} bytes)")
        signal_header = handle.read(HEADER_BYTES * count)
        if len(signal_header) < HEADER_BYTES * count:
            raise SignalError("EDF signal headers truncated")

    def field(offset: int, width: int) -> list[bytes]:
        start = offset * count
        return [signal_header[start + i * width:start + (i + 1) * width] for i in range(count)]

    labels = [_text(b) for b in field(0, 16)]
    transducers = [_text(b) for b in field(16, 80)]
    units = [_text(b) for b in field(96, 8)]
    phys_min = [_number(b, "physical minimum") for b in field(104, 8)]
    phys_max = [_number(b, "physical maximum") for b in field(112, 8)]
    dig_min = [int(_number(b, "digital minimum")) for b in field(120, 8)]
    dig_max = [int(_number(b, "digital maximum")) for b in field(128, 8)]
    prefilters = [_text(b) for b in field(136, 80)]
    per_record = [int(_number(b, "samples per record")) for b in field(216, 8)]
    if any(n < 0 for n in per_record) or sum(per_record) == 0:
        raise SignalError("EDF header: wrong samples per record")
    width = 3 if bdf else 2
    record_bytes = sum(per_record) * width
    available = max(0, (size - header_bytes) // record_bytes)
    notes = []
    if records < 0 or records > available:
        if records > available:
            notes.append(f"The header announces {records} data records but the file holds {available} (truncated).")
        records = available
    offsets = np.cumsum([0] + per_record[:-1]) * width
    data = (np.memmap(path, dtype=np.uint8, mode="r", offset=header_bytes, shape=(records, record_bytes))
            if records else np.zeros((0, record_bytes), dtype=np.uint8))

    annotation_signals = [i for i, label in enumerate(labels) if label in ("EDF Annotations", "BDF Annotations")]
    signal_indices = [i for i in range(count) if i not in annotation_signals]
    scale = []
    for i in range(count):
        span = dig_max[i] - dig_min[i]
        gain = (phys_max[i] - phys_min[i]) / span if span else 1.0
        scale.append((gain, phys_min[i] - dig_min[i] * gain))

    def digital(i: int, first_record: int, last_record: int) -> np.ndarray:
        block = data[first_record:last_record, offsets[i]:offsets[i] + per_record[i] * width]
        if not bdf:
            return np.ascontiguousarray(block).view("<i2").reshape(-1).astype(np.int32)
        raw = np.ascontiguousarray(block).reshape(-1, 3).astype(np.int32)
        values = raw[:, 0] | (raw[:, 1] << 8) | (raw[:, 2] << 16)
        return np.where(values >= 1 << 23, values - (1 << 24), values)

    def read(channel: int, start: int, length: int) -> np.ndarray:
        i = signal_indices[channel]
        n = per_record[i]
        if length <= 0 or n == 0:
            return np.zeros(0)
        first, last = start // n, min(records, (start + length - 1) // n + 1)
        values = digital(i, first, last)[start - first * n:start - first * n + length]
        gain, offset = scale[i]
        return values * gain + offset

    channels = [Channel(name=labels[i], unit=units[i], fs=(per_record[i] / record_s) if record_s > 0 else 0.0,
                        samples=records * per_record[i], transducer=transducers[i], prefilter=prefilters[i],
                        physical_range=(phys_min[i], phys_max[i]), digital_range=(dig_min[i], dig_max[i]))
                   for i in signal_indices]

    annotations: list[Annotation] = []
    starts: list[float] = []
    for i in annotation_signals:
        block_bytes = per_record[i] * width
        for record in range(records):
            raw = bytes(data[record, offsets[i]:offsets[i] + block_bytes])
            for number, (onset, duration, texts) in enumerate(parse_tals(raw)):
                # the first TAL of a record keeps the time (its first text is empty); annotations may follow in it
                if number == 0 and i == annotation_signals[0]:
                    starts.append(onset)
                for text in texts:
                    if len(annotations) < MAX_ANNOTATIONS:
                        annotations.append(Annotation(onset, duration, text))
    if len(annotations) >= MAX_ANNOTATIONS:
        notes.append(f"Only the first {MAX_ANNOTATIONS} annotations are read.")
    annotations.sort(key=lambda a: a.onset)

    patient_text = _text(header[8:88])
    recording_text = _text(header[88:168])
    ids, shown = _patient_fields(patient_text, plus)
    start_date = _text(header[168:176])
    start_time = _text(header[176:184])
    year = ""
    found = re.match(r"\d\d\.\d\d\.(\d\d)$", start_date)
    if found:
        two = int(found.group(1))
        year = str(1900 + two if two >= 85 else 2000 + two)
    plus_date = re.search(r"Startdate \d\d-[A-Z]{3}-(\d{4})", recording_text)
    if plus_date:
        year = plus_date.group(1)
    kind = ("BDF+" if bdf else "EDF+") + ("D" if discontinuous else "C") if plus else ("BDF" if bdf else "EDF")
    duration = records * record_s
    if discontinuous and starts:
        duration = max(starts) + record_s
        gaps = sum(1 for a, b in zip(starts, starts[1:]) if b - a > record_s + 1e-6)
        notes.append(f"Discontinuous recording: {gaps} gaps between data records; times are from the record "
                     "time-stamps, the plotted samples are the records one after the other.")
    recording_ids, recording_shown = _recording_fields(recording_text, plus)
    ids += recording_ids
    info = [("Recorded", f"{year} (day and month masked), start {start_time}" if year else ""),
            ("Data records", f"{records} of {record_s:g} s")] + shown + recording_shown
    if any(dig_max[i] <= dig_min[i] for i in signal_indices):
        notes.append("Some channels have a digital maximum not above the minimum: their values are not scaled.")
    recording = Recording(format=kind, channels=channels, duration_s=duration, read=read, annotations=annotations,
                          info=info, patient=ids, notes=notes)
    recording.ecg = looks_like_ecg(recording)
    return recording


def write_edf(path: Path, signals: list[tuple[str, str, float, np.ndarray]], record_s: float = 1.0,
              patient: str = "X X X X", recording: str = "Startdate X X X X", annotations=(), bdf: bool = False,
              start_date: str = "01.01.24", start_time: str = "00.00.00") -> Path:
    """
    A small EDF+ / BDF+ writer (the tests build files with it): signals = (label, unit, fs, physical values);
    annotations = (onset, duration | None, text). The physical range of each signal is its min / max.
    """
    width = 3 if bdf else 2
    dmax = (1 << 23) - 1 if bdf else 32767
    dmin = -dmax - 1
    per_record = [int(round(fs * record_s)) for _, _, fs, _ in signals]
    records = max(int(np.ceil(len(v) / n)) for (_, _, _, v), n in zip(signals, per_record))
    labels = [s[0] for s in signals] + ["BDF Annotations" if bdf else "EDF Annotations"]
    first_tal = "+0\x14\x14\x00" + "".join(f"+{onset:g}" + (f"\x15{duration:g}" if duration else "")
                                           + f"\x14{text}\x14\x00" for onset, duration, text in annotations)
    ann_samples = -(-(len(first_tal.encode()) + 16) // width)
    per_record.append(ann_samples)
    count = len(labels)

    def pad(text: str, n: int) -> bytes:
        return text.encode("ascii")[:n].ljust(n, b" ")

    ranges = []
    for _, _, _, values in signals:
        lo, hi = float(np.min(values)), float(np.max(values))
        ranges.append((lo, hi if hi > lo else lo + 1))
    head = (b"\xffBIOSEMI" if bdf else pad("0", 8)) + pad(patient, 80) + pad(recording, 80) + pad(start_date, 8) \
        + pad(start_time, 8) + pad(str(HEADER_BYTES * (count + 1)), 8) + pad(("BDF+C" if bdf else "EDF+C"), 44) \
        + pad(str(records), 8) + pad(f"{record_s:g}", 8) + pad(str(count), 4)
    units = [s[1] for s in signals] + [""]
    columns = [
        [pad(label, 16) for label in labels], [pad("", 80)] * count, [pad(u, 8) for u in units],
        [pad(f"{r[0]:.6g}", 8) for r in ranges] + [pad("-1", 8)], [pad(f"{r[1]:.6g}", 8) for r in ranges] + [pad("1", 8)],
        [pad(str(dmin), 8)] * count, [pad(str(dmax), 8)] * count, [pad("", 80)] * count,
        [pad(str(n), 8) for n in per_record], [pad("", 32)] * count,
    ]
    out = bytearray(head + b"".join(b"".join(c) for c in columns))
    for record in range(records):
        for (_, _, _, values), n, (lo, hi) in zip(signals, per_record, ranges):
            chunk = np.zeros(n)
            piece = np.asarray(values[record * n:(record + 1) * n], dtype=np.float64)
            chunk[:len(piece)] = piece
            digital = np.round((chunk - lo) / (hi - lo) * (dmax - dmin) + dmin).astype(np.int64)
            if bdf:
                digital = digital & 0xFFFFFF
                out += np.stack([digital & 0xFF, (digital >> 8) & 0xFF, (digital >> 16) & 0xFF], 1).astype(np.uint8).tobytes()
            else:
                out += digital.astype("<i2").tobytes()
        tal = (first_tal if record == 0 else f"+{record * record_s:g}\x14\x14\x00").encode()
        out += tal[:ann_samples * width].ljust(ann_samples * width, b"\x00")
    Path(path).write_bytes(bytes(out))
    return Path(path)

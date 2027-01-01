"""
Infrared spectra readers, each returning a Spectrum (x, y, the units as the file states them, metadata):

  JCAMP-DX    .jdx / .dx / .jcamp: the labelled data records (##LABEL=value) and the data tables (X++(Y..Y)) in
              AFFN or in the compressed ASDF forms: SQZ (@ A-I a-i), DIF (% J-R j-r, with the Y check value that
              repeats the last Y of the previous line) and DUP (S-Z s); XFACTOR / YFACTOR applied, X rebuilt from
              FIRSTX / LASTX / NPOINTS; (XY..XY) tables as pairs. The first block holding data is read (a compound
              file's LINK block is skipped).
  OMNIC .spa  Thermo Nicolet: the directory of 16-byte entries from offset 304 (key 2 = data header: points, x / y
              unit codes, first / last x; key 3 = the float32 intensities), the title at offset 30
  .spc        Galactic / Thermo GRAMS, new format (0x4B / 0x4C): the 512-byte main header (flags, exponent, points,
              first / last x, x / y type codes, resolution text, comment), an optional float32 X array, the first
              sub-file (32-byte sub-header, scaled 32 / 16-bit integers or float32 Y). The old 0x4D format and
              multi-file archives beyond the first spectrum are noted, not read.
  Bruker OPUS numeric extensions (.0, .1...): through brukeropus when installed (absorbance, transmittance,
              reflectance, ATR... blocks; resolution, scans); without it an "install brukeropus" message
  CSV / TXT   two numeric columns (wavenumber, value), recognised by content (engine/formats/scientific_files/detect.py); the header
              line, when present, names the y quantity

Every reader bounds what it reads (MAX_POINTS, MAX_FILE_BYTES) and never trusts sizes written in the file.
"""

from __future__ import annotations

import re
import struct
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from engine.formats.scientific_files import ScienceError
from engine.formats.common.budget import check_size

MAX_POINTS = 5_000_000
MAX_FILE_BYTES = 256 * 1024 * 1024
SQZ = {"@": 0, **{c: i + 1 for i, c in enumerate("ABCDEFGHI")}, **{c: -(i + 1) for i, c in enumerate("abcdefghi")}}
DIF = {"%": 0, **{c: i + 1 for i, c in enumerate("JKLMNOPQR")}, **{c: -(i + 1) for i, c in enumerate("jklmnopqr")}}
DUP = {**{c: i + 1 for i, c in enumerate("STUVWXYZ")}, "s": 9}
AFFN = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[Ee][+-]?\d+)?")
# an ASDF character; E / e only when not an exponent (an exponent always follows a digit or a point)
COMPRESSED_MARK = re.compile(r"[@A-DF-Ia-df-i%J-Rj-rS-Zs]|(?<![\d.])[Ee]")
AFFN_PLAIN = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)")            # in compressed lines E / e are SQZ digits
SPA_X_UNITS = {1: "cm-1", 2: "data points", 3: "nm", 4: "um", 32: "Raman shift cm-1"}
SPA_Y_UNITS = {17: "absorbance", 16: "transmittance %", 11: "reflectance %", 12: "log(1/R)", 20: "Kubelka-Munk",
               21: "reflectance", 22: "volts", 26: "photoacoustic", 31: "Raman intensity", 15: "single beam"}
SPC_X_UNITS = {0: "arbitrary", 1: "cm-1", 2: "um", 3: "nm", 4: "seconds", 5: "minutes", 6: "Hz", 7: "kHz",
               8: "MHz", 9: "m/z", 10: "ppm", 11: "days", 12: "years", 13: "Raman shift cm-1", 14: "eV"}
SPC_Y_UNITS = {0: "arbitrary", 1: "interferogram", 2: "absorbance", 3: "Kubelka-Munk", 4: "counts", 5: "volts",
               6: "degrees", 7: "mA", 8: "mm", 9: "mV", 10: "log(1/R)", 11: "percent", 12: "intensity",
               13: "relative intensity", 14: "energy", 16: "decibel", 128: "transmittance", 129: "reflectance",
               130: "valley-peak", 131: "emission"}
OPUS_BLOCKS = (("a", "absorbance"), ("t", "transmittance"), ("atr", "ATR"), ("r", "reflectance"),
               ("km", "Kubelka-Munk"), ("logr", "log(reflectance)"), ("sm", "single-channel sample"))


@dataclass
class Spectrum:
    x: np.ndarray
    y: np.ndarray
    source: str                            # format read ("JCAMP-DX", "OMNIC .spa"...)
    x_unit: str = ""                       # as the file states it
    y_unit: str = ""
    title: str = ""
    resolution: float | None = None        # cm-1, when the file states it
    metadata: dict = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)


def _checked(path: Path) -> None:
    check_size(path, MAX_FILE_BYTES, ScienceError, "{name} is larger than {mb} MB: not read as a spectrum")


def _number(value) -> float | None:
    try:
        return float(str(value).strip().split()[0].replace(",", "."))
    except (ValueError, IndexError):
        return None


# --------------------------------------------------------------------------- #
# JCAMP-DX
# --------------------------------------------------------------------------- #

def _label(text: str) -> str:
    return re.sub(r"[\s\-/_]", "", text).upper()


def asdf_values(line: str) -> list[float]:
    """The numbers of one JCAMP data line in AFFN or ASDF (SQZ / DIF / DUP) form, DUP and DIF expanded."""
    line = line.split("$$", 1)[0]
    compressed = bool(COMPRESSED_MARK.search(line))
    values: list[float] = []
    last_dif: float | None = None            # the difference of the previous token when it was a DIF
    at = 0
    while at < len(line):
        char = line[at]
        if char in " \t,;":
            at += 1
            continue
        if compressed and (char in SQZ or char in DIF or char in DUP):
            match = re.match(r"\d*\.?\d*", line[at + 1:])
            digits = match.group(0) if match else ""
            at += 1 + len(digits)
            if char in DUP:
                count = int(str(DUP[char]) + (digits.split(".")[0] if digits else "")) - 1
                if count + len(values) > MAX_POINTS:             # many DUP tokens on one line add up too
                    raise ScienceError("JCAMP DUP count too large")
                for _ in range(max(0, count)):
                    if not values:
                        break
                    values.append(values[-1] + last_dif if last_dif is not None else values[-1])
                continue
            table = SQZ if char in SQZ else DIF
            sign = -1 if table[char] < 0 else 1
            magnitude = float(f"{abs(table[char])}{digits}") if digits else float(abs(table[char]))
            value = sign * magnitude
            if table is DIF:
                if not values:
                    raise ScienceError("JCAMP DIF value without a previous value")
                last_dif = value
                values.append(values[-1] + value)
            else:
                last_dif = None
                values.append(value)
            continue
        match = (AFFN_PLAIN if compressed else AFFN).match(line, at)
        if not match:
            at += 1
            continue
        values.append(float(match.group(0)))
        last_dif = None
        at = match.end()
    return values


def _ends_in_dif(line: str) -> bool:
    tokens = re.findall(r"[@A-Ia-i%J-Rj-rS-Zs]|\d", line.split("$$", 1)[0])
    letters = [t for t in tokens if not t.isdigit()]
    while letters and letters[-1] in DUP:
        letters.pop()
    return bool(letters) and letters[-1] in DIF


def read_jcamp(path: Path) -> Spectrum:
    _checked(path)
    text = path.read_bytes().decode("latin-1", errors="replace")
    records: dict[str, str] = {}
    data_kind, data_label, data_lines = "", "", []
    current = ""
    for raw in text.splitlines():
        line = raw.rstrip()
        if line.startswith("##"):
            label, _, value = line[2:].partition("=")
            key = _label(label)
            if data_kind and key in ("END", "TITLE"):
                break                                  # the first data block is read
            current = key
            if key in ("XYDATA", "XYPOINTS", "PEAKTABLE", "DATATABLE"):
                data_kind, data_label = value.strip().upper().replace(" ", ""), key
                continue
            if key == "END" and records.get("BLOCKS"):
                continue                               # the end of a LINK block: the data is in the next one
            records.setdefault(key, value.strip())
            continue
        if data_kind:
            data_lines.append(line)
        elif current and line and not line.startswith("$$"):
            records[current] = records.get(current, "") + " " + line.strip()
    if not data_kind or not data_lines:
        raise ScienceError("no spectrum data table (##XYDATA / ##XYPOINTS / ##PEAK TABLE) in the JCAMP file")
    xfactor = _number(records.get("XFACTOR", 1)) or 1.0
    yfactor = _number(records.get("YFACTOR", 1)) or 1.0
    if "X++(Y..Y)" in data_kind or "X++(R..R)" in data_kind:
        ys: list[float] = []
        previous_dif = False
        for line in data_lines:
            if not line.strip() or line.lstrip().startswith("$$"):
                continue
            values = asdf_values(line)
            if not values:
                continue
            row = values[1:]                           # the first value is X
            if previous_dif and row:
                row = row[1:]                          # the Y check value repeats the last Y of the previous line
            ys.extend(row)
            previous_dif = _ends_in_dif(line)
            if len(ys) > MAX_POINTS:
                raise ScienceError(f"more than {MAX_POINTS:,} points")
        y = np.asarray(ys, dtype=float) * yfactor
        declared = _number(records.get("NPOINTS"))
        count = int(declared) if declared is not None and np.isfinite(declared) and 0 < declared <= MAX_POINTS else y.size
        if count and y.size > count:
            y = y[:count]
        first, last = _number(records.get("FIRSTX")), _number(records.get("LASTX"))
        if first is not None and last is not None and y.size > 1:
            x = np.linspace(first, last, y.size)
        else:
            delta = _number(records.get("DELTAX")) or 1.0
            x = (first or 0.0) + np.arange(y.size) * delta
    else:                                              # (XY..XY), (XY), (XYW..XYW)...
        numbers: list[float] = []
        for line in data_lines:
            numbers.extend(float(v) for v in AFFN.findall(line.split("$$", 1)[0]))
            if len(numbers) > 2 * MAX_POINTS:
                raise ScienceError(f"more than {MAX_POINTS:,} points")
        width = 3 if "XYW" in data_kind else 2
        pairs = np.asarray(numbers[:len(numbers) // width * width], dtype=float).reshape(-1, width)
        x, y = pairs[:, 0] * xfactor, pairs[:, 1] * yfactor
    spectrum = Spectrum(x=x, y=y, source="JCAMP-DX " + records.get("JCAMPDX", "").split("$$")[0].strip(),
                        x_unit=records.get("XUNITS", ""), y_unit=records.get("YUNITS", ""),
                        title=records.get("TITLE", ""))
    spectrum.resolution = _number(records.get("RESOLUTION"))
    for key in ("DATATYPE", "ORIGIN", "STATE", "SAMPLINGPROCEDURE", "SPECTROMETER/DATASYSTEM", "SPECTROMETERDATASYSTEM",
                "INSTRUMENTPARAMETERS", "DATE", "LONGDATE", "MOLFORM", "CASREGISTRYNO", "NAMES"):
        if records.get(key):
            spectrum.metadata[key.title().replace("system", " system")] = records[key][:160]
    if data_label == "PEAKTABLE" or "PEAK" in records.get("DATATYPE", "").upper():
        spectrum.notes.append("the file holds a peak table (sticks), not a continuous spectrum")
    return spectrum


# --------------------------------------------------------------------------- #
# Thermo OMNIC .spa
# --------------------------------------------------------------------------- #

def read_spa(path: Path) -> Spectrum:
    _checked(path)
    data = path.read_bytes()
    if not data.startswith(b"Spectral Data File"):
        raise ScienceError("not an OMNIC .spa file")
    title = data[30:286].split(b"\x00", 1)[0].decode("latin-1", errors="replace").strip()
    header_at = intensity_at = intensity_size = None
    for position in range(304, min(len(data) - 16, 304 + 16 * 256), 16):
        key = data[position]
        if key == 2 and header_at is None:
            header_at = struct.unpack_from("<I", data, position + 2)[0]
        elif key == 3 and intensity_at is None:
            intensity_at, intensity_size = struct.unpack_from("<II", data, position + 2)
        elif key in (0, 1) and position > 304:
            break
    if header_at is None or intensity_at is None or header_at + 24 > len(data):
        raise ScienceError("the .spa directory has no data header / intensities")
    points = struct.unpack_from("<I", data, header_at + 4)[0]
    x_code, y_code = data[header_at + 8], data[header_at + 12]
    first, last = struct.unpack_from("<ff", data, header_at + 16)
    count = min(points, intensity_size // 4, (len(data) - intensity_at) // 4, MAX_POINTS)
    if count < 2:
        raise ScienceError("the .spa file holds no intensities")
    y = np.frombuffer(data, dtype="<f4", count=count, offset=intensity_at).astype(float)
    x = np.linspace(first, last, count)
    return Spectrum(x=x, y=y, source="Thermo OMNIC .spa", x_unit=SPA_X_UNITS.get(x_code, f"code {x_code}"),
                    y_unit=SPA_Y_UNITS.get(y_code, f"code {y_code}"), title=title)


# --------------------------------------------------------------------------- #
# Galactic .spc
# --------------------------------------------------------------------------- #

def read_spc(path: Path) -> Spectrum:
    _checked(path)
    data = path.read_bytes()
    if len(data) < 512:
        raise ScienceError("the .spc file is shorter than its 512-byte header")
    flags, version = data[0], data[1]
    if version == 0x4D:
        raise ScienceError("old-format (pre-1996) .spc files are not read; export it again as a new .spc or JCAMP-DX")
    if version not in (0x4B, 0x4C):
        raise ScienceError("not a Galactic .spc file")
    order = "<" if version == 0x4B else ">"
    exponent = struct.unpack_from("b", data, 3)[0]
    points = struct.unpack_from(order + "I", data, 4)[0]
    first, last = struct.unpack_from(order + "dd", data, 8)
    subfiles = struct.unpack_from(order + "I", data, 24)[0]
    x_code, y_code = data[28], data[29]
    resolution = data[36:45].split(b"\x00", 1)[0].decode("latin-1", errors="replace").strip()
    comment = data[88:218].split(b"\x00", 1)[0].decode("latin-1", errors="replace").strip()
    if not 1 < points <= MAX_POINTS:
        raise ScienceError(f".spc with {points} points refused")
    at = 512
    x = None
    if flags & 0x80 and not flags & 0x40:                   # TXVALS: one X array shared by the sub-files
        if at + 4 * points > len(data):
            raise ScienceError(".spc X array truncated")
        x = np.frombuffer(data, dtype=order + "f4", count=points, offset=at).astype(float)
        at += 4 * points
    if flags & 0x40:
        raise ScienceError("XYXY multi-file .spc archives are not read (export the spectrum on its own)")
    if at + 32 > len(data):
        raise ScienceError(".spc sub-file header missing")
    sub_exponent = struct.unpack_from("b", data, at + 1)[0]
    at += 32
    use_exponent = exponent if not (flags & 0x04) else sub_exponent
    if use_exponent == -128:                                # float32 values
        if at + 4 * points > len(data):
            raise ScienceError(".spc data truncated")
        y = np.frombuffer(data, dtype=order + "f4", count=points, offset=at).astype(float)
    elif flags & 0x01:                                      # 16-bit integers
        if at + 2 * points > len(data):
            raise ScienceError(".spc data truncated")
        y = np.frombuffer(data, dtype=order + "i2", count=points, offset=at).astype(float) * 2.0 ** (use_exponent - 16)
    else:
        if at + 4 * points > len(data):
            raise ScienceError(".spc data truncated")
        raw = np.frombuffer(data, dtype=order + "i4", count=points, offset=at)
        y = raw.astype(float) * 2.0 ** (use_exponent - 32)
    if x is None:
        x = np.linspace(first, last, points)
    spectrum = Spectrum(x=x, y=y, source="Galactic .spc", x_unit=SPC_X_UNITS.get(x_code, f"code {x_code}"),
                        y_unit=SPC_Y_UNITS.get(y_code, f"code {y_code}"), title=comment)
    spectrum.resolution = _number(resolution)
    if subfiles > 1:
        spectrum.notes.append(f"{subfiles} sub-files: the first one is described")
    return spectrum


# --------------------------------------------------------------------------- #
# Bruker OPUS
# --------------------------------------------------------------------------- #

def read_opus(path: Path) -> Spectrum:
    _checked(path)
    try:
        from brukeropus import read_opus as open_opus  # type: ignore
    except ImportError as exc:
        raise ScienceError("Bruker OPUS files need the brukeropus package, not installed in the engine's Python "
                           "(pip install brukeropus); or export the spectrum from OPUS as JCAMP-DX / CSV") from exc
    try:
        opus = open_opus(str(path))
    except Exception as exc:                               # the library's own parse errors
        raise ScienceError(f"OPUS file not read: {type(exc).__name__}: {exc}") from exc
    if not opus:
        raise ScienceError("not a Bruker OPUS file")
    keys = list(getattr(opus, "data_keys", []) or [])
    for key, label in OPUS_BLOCKS:
        if key in keys:
            block = getattr(opus, key)
            break
    else:
        raise ScienceError("the OPUS file holds no spectrum block (only interferograms or phases)" if keys
                           else "the OPUS file holds no data block")
    try:
        x = np.asarray(block.wn, dtype=float)
        x_unit = "cm-1"
    except AttributeError:
        x = np.asarray(block.x, dtype=float)
        x_unit = str(getattr(block.params, "dxu", "") or "")
    y = np.asarray(block.y, dtype=float)
    spectrum = Spectrum(x=x, y=y, source="Bruker OPUS", x_unit=x_unit, y_unit=label,
                        title=str(getattr(block, "label", "") or ""))
    params = getattr(opus, "params", None)
    for name, label_text in (("res", "resolution"), ("nss", "sample scans"), ("ins", "instrument"),
                             ("src", "source"), ("bms", "beamsplitter"), ("dtc", "detector")):
        try:
            value = getattr(params, name)
        except (AttributeError, KeyError):
            continue
        if value not in (None, ""):
            spectrum.metadata[label_text] = str(value)[:120]
    spectrum.resolution = _number(spectrum.metadata.get("resolution"))
    others = [label for key, label in OPUS_BLOCKS if key in keys and label != spectrum.y_unit]
    if others:
        spectrum.notes.append("other blocks in the file: " + ", ".join(others))
    return spectrum


# --------------------------------------------------------------------------- #
# Two-column tables
# --------------------------------------------------------------------------- #

def read_table(path: Path) -> Spectrum:
    _checked(path)
    text = path.read_bytes().decode("utf-8", errors="replace")
    if ";" in text[:4096] and "," in text[:4096]:
        text = text.replace(",", ".")
    header = ""
    xs, ys = [], []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped[0] in "#%;":
            if not xs and stripped:
                header = header or stripped.lstrip("#%; ")
            continue
        fields = [f for f in re.split(r"[,;\t ]+", stripped) if f]
        if len(fields) != 2:
            if not xs:
                header = header or stripped
            continue
        try:
            xs.append(float(fields[0]))
            ys.append(float(fields[1]))
        except ValueError:
            if not xs:
                header = header or stripped
            continue
        if len(xs) > MAX_POINTS:
            raise ScienceError(f"more than {MAX_POINTS:,} rows")
    if len(xs) < 2:
        raise ScienceError("no two-column numeric data")
    names = [n.strip().strip('"') for n in re.split(r"[,;\t]+", header)] if header else []
    return Spectrum(x=np.asarray(xs), y=np.asarray(ys), source="two-column table",
                    x_unit=names[0] if names else "", y_unit=names[1] if len(names) > 1 else "")


def read_spectrum(path: Path) -> Spectrum:
    from engine.formats.scientific_files.detect import JCAMP_SUFFIXES, is_opus_file

    suffix = path.suffix.lower()
    if suffix in JCAMP_SUFFIXES:
        return read_jcamp(path)
    if suffix == ".spa":
        return read_spa(path)
    if suffix == ".spc":
        return read_spc(path)
    if is_opus_file(path):
        return read_opus(path)
    return read_table(path)

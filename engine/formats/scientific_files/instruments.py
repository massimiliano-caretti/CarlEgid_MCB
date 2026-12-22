"""
Open instrument formats of the analytical laboratory, read without any library beyond numpy:

  ANDI (.cdf)  ASTM E1947 / E2077 chromatography and mass-spectrometry data in netCDF 3 (classic or 64-bit offset,
               read by read_netcdf3 below: header, attributes, fixed and record variables). ANDI-CHROM: the detector
               trace (ordinate_values) on its time axis (actual_delay_time + i x actual_sampling_interval, or
               raw_data_retention); ANDI-MS: the total ion current per scan (total_intensity, else summed from
               intensity_values) at scan_acquisition_time
  mzML         HUPO-PSI mzML 1.1 (also indexedmzML), streamed: the TIC chromatogram when stored, else the total ion
               current of every MS1 spectrum at its scan start time; base64 arrays, zlib or not, 32 / 64-bit
               floats (MS-Numpress arrays are refused); mzml_spectra() yields the MS/MS spectra with their precursor
               m/z for chem_analyze msms_match
  XRDML        PANalytical X-ray diffraction XML: the 2Theta positions (start / end or a list) and the counts or
               intensities of the first scan
  Bruker 1r    the processed real 1D NMR spectrum of a TopSpin experiment (<expno>/pdata/<procno>/1r) with the procs
               parameters next to it: SI points, int32 (DTYPP 0, scaled by 2^NC_proc) or float64 (DTYPP 2), byte
               order BYTORDP (0 little-endian); the ppm axis runs from OFFSET down by SW_p / SF / SI per point (the
               layout nmrglue and TopSpin's own documentation describe); the nucleus from ../../acqus, the title
               file next to it. Written to that published layout and checked on synthetic folders: no TopSpin
               folder of a real instrument was available (a 2D 2rr is not read)
  Bruker fid   a raw 1D FID with acqus next to it, made into a spectrum here (bruker_fid.py: group delay, window,
               zero filling, FFT, automatic phase, ppm axis)

read_trace(path) gives {"x", "y", "x_label", "y_label", "source", "metadata", "notes"}: chem_analyze reads these
files like a two-column table (chromatogram, peaks), and describe() / short_description() are what inspect_file and
the uploads say. Every file is untrusted: sizes and counts are bounded, XML with entity declarations is refused.
"""

from __future__ import annotations

import base64
import re
import struct
import zlib
from pathlib import Path
from typing import Iterator

import numpy as np

from engine.formats.scientific_files import ScienceError

MAX_FILE_BYTES = 2 * 1024 * 1024 * 1024
MAX_HEADER_BYTES = 16 * 1024 * 1024
MAX_VALUES = 200_000_000                     # values of one netCDF variable
MAX_SPECTRA = 500_000
NC_TYPES = {1: ("b", 1), 2: ("S1", 1), 3: (">i2", 2), 4: (">i4", 4), 5: (">f4", 4), 6: (">f8", 8)}
ANDI_CHROM = ("ordinate_values",)
ANDI_MS = ("scan_acquisition_time", "total_intensity", "intensity_values")


# --------------------------------------------------------------------------- #
# netCDF 3
# --------------------------------------------------------------------------- #

class NetCDF3:
    """Header of a netCDF 3 file and on-demand reading of its variables."""

    def __init__(self, path: Path):
        self.path = Path(path)
        with open(self.path, "rb") as handle:
            head = handle.read(MAX_HEADER_BYTES)
        if head[:3] != b"CDF" or len(head) < 8 or head[3] not in (1, 2):
            raise ScienceError(f"{self.path.name}: not a netCDF 3 file (CDF-1 / CDF-2)" +
                               (" (CDF-5 is not read)" if head[:4] == b"CDF\x05" else ""))
        self._data, self._at, self._offset = head, 4, 8 if head[3] == 2 else 4
        self.records = self._int()
        self.dimensions = [(self._name(), self._int()) for _ in range(self._list(0x0A))]
        self.attributes = self._attributes()
        self.variables: dict[str, dict] = {}
        for _ in range(self._list(0x0B)):
            name = self._name()
            dims = [self._int() for _ in range(self._int())]
            attributes = self._attributes()
            kind, vsize = self._int(), self._int()
            begin = self._int() if self._offset == 4 else self._int8()
            if kind not in NC_TYPES or any(d >= len(self.dimensions) for d in dims):
                raise ScienceError(f"{self.path.name}: variable {name!r} has an unknown type or dimension")
            self.variables[name] = {"dims": dims, "attributes": attributes, "type": kind, "vsize": vsize,
                                    "begin": begin}
        record = [n for n, v in self.variables.items() if v["dims"] and self.dimensions[v["dims"][0]][1] == 0]
        self._record_size = sum(self.variables[n]["vsize"] for n in record)
        if len(record) == 1:                           # one record variable: its records are not padded
            v = self.variables[record[0]]
            self._record_size = int(np.prod([self.dimensions[d][1] for d in v["dims"][1:]] or [1])) * \
                NC_TYPES[v["type"]][1]

    def _take(self, size: int) -> bytes:
        if self._at + size > len(self._data):
            raise ScienceError(f"{self.path.name}: netCDF header cut short")
        chunk = self._data[self._at:self._at + size]
        self._at += size
        return chunk

    def _int(self) -> int:
        return struct.unpack(">i", self._take(4))[0] & 0xFFFFFFFF

    def _int8(self) -> int:
        return struct.unpack(">q", self._take(8))[0]

    def _list(self, tag: int) -> int:
        kind, count = self._int(), self._int()
        if kind not in (0, tag) or count > 100_000:
            raise ScienceError(f"{self.path.name}: damaged netCDF header")
        return count if kind else 0

    def _name(self) -> str:
        size = self._int()
        text = self._take(size).decode("utf-8", errors="replace")
        self._take(-size % 4)
        return text

    def _attributes(self) -> dict:
        found = {}
        for _ in range(self._list(0x0C)):
            name, kind, count = self._name(), self._int(), self._int()
            if kind not in NC_TYPES:
                raise ScienceError(f"{self.path.name}: attribute {name!r} of unknown type")
            dtype, size = NC_TYPES[kind]
            raw = self._take(count * size)
            self._take(-(count * size) % 4)
            if kind == 2:
                found[name] = raw.split(b"\x00")[0].decode("latin-1").strip()
            else:
                values = np.frombuffer(raw, dtype=dtype)
                found[name] = values.item() if count == 1 else values.tolist()
        return found

    def shape(self, name: str) -> tuple[int, ...]:
        dims = self.variables[name]["dims"]
        return tuple(self.records if self.dimensions[d][1] == 0 else self.dimensions[d][1] for d in dims)

    def read(self, name: str) -> np.ndarray:
        if name not in self.variables:
            raise ScienceError(f"{self.path.name}: no variable {name!r}")
        variable = self.variables[name]
        dtype, size = NC_TYPES[variable["type"]]
        shape = self.shape(name)
        count = int(np.prod(shape or (1,)))
        if count > MAX_VALUES:
            raise ScienceError(f"{self.path.name}: {name} holds {count:,} values (the limit is {MAX_VALUES:,})")
        record = bool(variable["dims"]) and self.dimensions[variable["dims"][0]][1] == 0
        with open(self.path, "rb") as handle:
            if not record:
                handle.seek(variable["begin"])
                raw = handle.read(count * size)
            else:
                per_record = count // max(1, shape[0]) * size
                parts = []
                for r in range(shape[0]):
                    handle.seek(variable["begin"] + r * self._record_size)
                    parts.append(handle.read(per_record))
                raw = b"".join(parts)
        if len(raw) < count * size:
            raise ScienceError(f"{self.path.name}: {name} is cut short")
        values = np.frombuffer(raw, dtype=dtype)
        return values.reshape(shape) if shape else values


def _netcdf_head_is_andi(path: Path) -> bool:
    try:
        nc = NetCDF3(path)
    except (ScienceError, OSError, struct.error, ValueError):
        return False
    return any(name in nc.variables for name in ANDI_CHROM + ANDI_MS)


def read_andi(path: Path) -> dict:
    nc = NetCDF3(path)
    meta = {key: nc.attributes[key] for key in ("sample_name", "sample_id", "detector_name", "detector_unit",
                                                 "injection_date_time_stamp", "experiment_title", "operator_name",
                                                 "test_ionization_mode", "aia_template_revision")
            if nc.attributes.get(key) not in (None, "")}
    notes: list[str] = []
    if "ordinate_values" in nc.variables:
        y = nc.read("ordinate_values").astype(float).ravel()
        if "raw_data_retention" in nc.variables and nc.shape("raw_data_retention") == (y.size,):
            seconds = nc.read("raw_data_retention").astype(float)
        else:
            interval = float(np.ravel(nc.read("actual_sampling_interval"))[0]) \
                if "actual_sampling_interval" in nc.variables else 0.0
            delay = float(np.ravel(nc.read("actual_delay_time"))[0]) if "actual_delay_time" in nc.variables else 0.0
            if interval <= 0:
                raise ScienceError(f"{path.name}: ANDI chromatogram without a sampling interval")
            seconds = delay + interval * np.arange(y.size)
        unit = str(nc.attributes.get("retention_unit") or "seconds").lower()
        x = seconds / 60.0 if unit.startswith("s") else seconds
        return {"x": x, "y": y, "x_label": "time (min)", "y_label": str(nc.attributes.get("detector_unit") or
                                                                         "signal"),
                "source": "ANDI chromatography (netCDF, ASTM E1947)", "metadata": meta, "notes": notes}
    if "scan_acquisition_time" in nc.variables:
        seconds = nc.read("scan_acquisition_time").astype(float).ravel()
        total = nc.read("total_intensity").astype(float).ravel() if "total_intensity" in nc.variables else None
        if total is None or not np.any(total):
            counts = nc.read("point_count").astype(np.int64).ravel()
            intensities = nc.read("intensity_values").astype(float).ravel()
            ends = np.cumsum(counts)
            if counts.size != seconds.size or np.any(counts < 0) or (ends.size and ends[-1] > intensities.size):
                raise ScienceError(f"{path.name}: the scans' point counts do not match the intensities")
            running = np.concatenate([[0.0], np.cumsum(intensities)])
            total = running[ends] - running[ends - counts]
            notes.append("total ion current summed from the scans' intensities")
        meta["scans"] = int(seconds.size)
        return {"x": seconds / 60.0, "y": total, "x_label": "time (min)", "y_label": "total ion current",
                "source": "ANDI mass spectrometry (netCDF, ASTM E2077)", "metadata": meta, "notes": notes}
    raise ScienceError(f"{path.name}: a netCDF file, but not ANDI chromatography or mass-spectrometry data")


# --------------------------------------------------------------------------- #
# mzML
# --------------------------------------------------------------------------- #

def _check_xml_head(path: Path) -> None:
    with open(path, "rb") as handle:
        head = handle.read(65536).decode("latin-1")
    if re.search(r"<!(ENTITY|DOCTYPE)", head):
        raise ScienceError(f"{path.name}: XML with a document type or entity declarations refused")


def _decode(binary: str, params: dict) -> np.ndarray:
    if any(accession in params for accession in ("MS:1002312", "MS:1002313", "MS:1002314")):
        raise ScienceError("MS-Numpress compressed arrays are not read (convert with msconvert without numpress)")
    raw = base64.b64decode(binary or "")
    if "MS:1000574" in params:                                  # zlib compression
        raw = zlib.decompress(raw)
    return np.frombuffer(raw, dtype="<f4" if "MS:1000521" in params else "<f8").astype(float)


def _iter_mzml(path: Path) -> Iterator[dict]:
    """
    {"kind": spectrum | chromatogram, "id", "params": {accession: (value, unit)}, "arrays": {mz | intensity | time:
    (base64 text, {accession: value})}, "precursor"} of every spectrum and chromatogram, streamed in one pass.
    """
    from xml.etree import ElementTree

    _check_xml_head(path)
    if path.stat().st_size > MAX_FILE_BYTES:
        raise ScienceError(f"{path.name} is larger than {MAX_FILE_BYTES // 1024 ** 3} GB")
    count = 0
    try:
        for _, element in ElementTree.iterparse(path, events=("end",)):
            tag = element.tag.rsplit("}", 1)[-1]
            if tag not in ("spectrum", "chromatogram"):
                continue
            count += 1
            if count > MAX_SPECTRA:
                raise ScienceError(f"{path.name}: more than {MAX_SPECTRA:,} spectra and chromatograms")
            params, arrays, precursor = {}, {}, None
            for item in element.iter():
                if item.tag.endswith("cvParam") and item.get("accession"):
                    params.setdefault(item.get("accession"), (item.get("value") or "", item.get("unitAccession") or ""))
            for array in (e for e in element.iter() if e.tag.endswith("binaryDataArray")):
                keys = {p.get("accession"): p.get("unitAccession") or p.get("value") or ""
                        for p in array if p.tag.endswith("cvParam")}
                binary = next((e.text for e in array if e.tag.endswith("binary")), "")
                kind = "mz" if "MS:1000514" in keys else "intensity" if "MS:1000515" in keys else \
                    "time" if "MS:1000595" in keys else ""
                if kind:
                    arrays[kind] = (binary, keys)
            for ion in (e for e in element.iter() if e.tag.endswith("selectedIon")):
                for p in ion:
                    if p.get("accession") == "MS:1000744":
                        precursor = float(p.get("value"))
            yield {"kind": tag, "id": element.get("id") or "", "params": params, "arrays": arrays,
                   "precursor": precursor}
            element.clear()
    except ElementTree.ParseError as exc:
        raise ScienceError(f"{path.name}: malformed mzML ({exc})") from exc


def _minutes(values, unit: str):
    """Times in minutes from an mzML unit (UO:0000010 second, UO:0000031 minute; seconds when unstated)."""
    return values if unit == "UO:0000031" else values / 60.0


def read_mzml(path: Path) -> dict:
    path = Path(path)
    times, totals, levels, stored = [], [], {}, None
    for item in _iter_mzml(path):
        if item["kind"] == "chromatogram":
            if stored is None and "MS:1000235" in item["params"] and {"time", "intensity"} <= set(item["arrays"]):
                binary, keys = item["arrays"]["time"]
                stored = (_minutes(_decode(binary, keys), keys.get("MS:1000595", "")),
                          _decode(*item["arrays"]["intensity"]))
            continue
        level = item["params"].get("MS:1000511", ("1", ""))[0]
        levels[level] = levels.get(level, 0) + 1
        start = item["params"].get("MS:1000016")
        if level != "1" or start is None:
            continue
        total = item["params"].get("MS:1000285", (None, ""))[0]
        if total is None and "intensity" in item["arrays"]:
            total = float(_decode(*item["arrays"]["intensity"]).sum())
        times.append(float(_minutes(float(start[0]), start[1])))
        totals.append(float(total or 0.0))
    meta = {f"MS{level} spectra": count for level, count in sorted(levels.items())}
    if stored is not None:
        return {"x": stored[0], "y": stored[1], "x_label": "time (min)", "y_label": "total ion current",
                "source": "mzML (stored TIC chromatogram)", "metadata": meta, "notes": []}
    if not times:
        raise ScienceError(f"{path.name}: no TIC chromatogram and no MS1 spectrum with a scan start time")
    return {"x": np.asarray(times), "y": np.asarray(totals), "x_label": "time (min)", "y_label": "total ion current",
            "source": "mzML (TIC of the MS1 spectra)", "metadata": meta, "notes": []}


def mzml_spectra(path: Path, ms_level: str = "2") -> Iterator[dict]:
    """The spectra of one MS level as {"name", "precursormz", "peaks": [(m/z, intensity)]} (signals.spectra_of)."""
    for item in _iter_mzml(Path(path)):
        if item["kind"] != "spectrum" or item["params"].get("MS:1000511", ("1", ""))[0] != ms_level or \
                "mz" not in item["arrays"]:
            continue
        mz = _decode(*item["arrays"]["mz"])
        intensity = _decode(*item["arrays"]["intensity"]) if "intensity" in item["arrays"] else np.ones_like(mz)
        yield {"name": item["id"], "precursormz": item["precursor"],
               "peaks": [(float(m), float(i)) for m, i in zip(mz, intensity)]}


# --------------------------------------------------------------------------- #
# XRDML
# --------------------------------------------------------------------------- #

def read_xrdml(path: Path) -> dict:
    from engine.formats.common.safety import UnsafeDocument, safe_xml

    path = Path(path)
    try:
        root = safe_xml(path.read_bytes())
    except (UnsafeDocument, ValueError) as exc:
        raise ScienceError(f"{path.name}: {exc}") from exc

    def local(element) -> str:
        return element.tag.rsplit("}", 1)[-1]

    points = next((e for e in root.iter() if local(e) == "dataPoints"), None)
    if points is None:
        raise ScienceError(f"{path.name}: no dataPoints in this XRDML file")
    counts = next((e for e in points if local(e) in ("intensities", "counts")), None)
    if counts is None or not (counts.text or "").split():
        raise ScienceError(f"{path.name}: no intensities in the first scan")
    y = np.asarray([float(v) for v in counts.text.split()])
    axis = next((e for e in points if local(e) == "positions" and e.get("axis") == "2Theta"), None)
    if axis is None:
        raise ScienceError(f"{path.name}: no 2Theta positions")
    listed = next((e for e in axis if local(e) == "listPositions"), None)
    if listed is not None and listed.text:
        x = np.asarray([float(v) for v in listed.text.split()])
    else:
        start = float(next(e for e in axis if local(e) == "startPosition").text)
        end = float(next(e for e in axis if local(e) == "endPosition").text)
        x = np.linspace(start, end, y.size)
    if x.size != y.size:
        raise ScienceError(f"{path.name}: {x.size} positions for {y.size} intensities")
    meta = {}
    for name in ("sampleIdentifier", "wavelength", "usedWavelength", "anodeMaterial"):
        found = next((e for e in root.iter() if local(e) == name), None)
        if found is not None:
            text = " ".join(f"{local(c)} {c.text.strip()}" for c in found if (c.text or "").strip()) or \
                (found.text or found.get("id") or found.get("name") or "").strip()
            if text:
                meta[name] = text[:120]
    time = next((e for e in points if local(e) == "commonCountingTime"), None)
    if time is not None and (time.text or "").strip():
        meta["counting time per step (s)"] = time.text.strip()
    return {"x": x, "y": y, "x_label": "2θ (deg)", "y_label": str(counts.get("unit") or "counts"),
            "source": "PANalytical XRDML (X-ray diffraction)", "metadata": meta, "notes": []}


# --------------------------------------------------------------------------- #
# Bruker TopSpin processed 1D spectrum (pdata/<procno>/1r + procs)
# --------------------------------------------------------------------------- #

BRUKER_PARAMETER = re.compile(r"^##\$?([A-Za-z0-9_]+)=\s*(.*)$")


def bruker_parameters(path: Path) -> dict[str, str]:
    """The ##$KEY= value lines of a TopSpin parameter file (procs, acqus); array values "(0..n)" are skipped."""
    found: dict[str, str] = {}
    if not path.is_file() or path.stat().st_size > MAX_HEADER_BYTES:
        return found
    for line in path.read_text(encoding="latin-1").splitlines():
        match = BRUKER_PARAMETER.match(line.strip())
        if match and not match.group(2).startswith("("):
            found[match.group(1)] = match.group(2).strip().strip("<>")
    return found


def is_bruker_1r(path: Path) -> bool:
    path = Path(path)
    return path.name == "1r" and (path.parent / "procs").is_file()


def read_bruker_1r(path: Path) -> dict:
    path = Path(path)
    procs = bruker_parameters(path.parent / "procs")
    try:
        size, offset = int(float(procs["SI"])), float(procs["OFFSET"])
        width, frequency = float(procs["SW_p"]), float(procs["SF"])
        kind, order = int(float(procs.get("DTYPP", "0"))), int(float(procs.get("BYTORDP", "0")))
        exponent = int(float(procs.get("NC_proc", "0")))
    except (KeyError, ValueError) as exc:
        raise ScienceError(f"{path.name}: the procs file lacks or garbles {exc}") from None
    if kind not in (0, 2) or size < 2 or frequency <= 0 or width <= 0:
        raise ScienceError(f"{path.name}: unsupported procs values (DTYPP {kind}, SI {size}, SF {frequency})")
    dtype = ("<" if order == 0 else ">") + ("i4" if kind == 0 else "f8")
    points = path.stat().st_size // np.dtype(dtype).itemsize
    if points != size:
        raise ScienceError(f"{path.name}: {points:,} values for SI {size:,} (a 2D spectrum, or 1r and procs do not "
                           "belong together)")
    y = np.fromfile(path, dtype=dtype).astype(float) * (2.0 ** exponent if kind == 0 else 1.0)
    x = offset - np.arange(size) * width / frequency / size
    acqus = bruker_parameters(path.parent.parent.parent / "acqus")
    meta = {"nucleus": acqus.get("NUC1", ""), "spectrometer frequency (MHz)": f"{frequency:g}",
            "spectral width (Hz)": f"{width:g}", "points": f"{size:,}", "solvent": acqus.get("SOLVENT", ""),
            "pulse program": acqus.get("PULPROG", "")}
    title = path.parent / "title"
    if title.is_file() and title.stat().st_size < 65536:
        meta["title"] = " ".join(title.read_text(encoding="latin-1").split())[:120]
    return {"x": x, "y": y, "x_label": "chemical shift (ppm)", "y_label": "intensity",
            "source": "Bruker TopSpin processed 1D NMR spectrum (1r)",
            "metadata": {key: value for key, value in meta.items() if value}, "notes": []}


# --------------------------------------------------------------------------- #
# Entry points
# --------------------------------------------------------------------------- #

def instrument_kind(path: Path, head: bytes) -> str | None:
    from engine.formats.scientific_files.bruker_fid import is_bruker_fid

    if is_bruker_1r(path):
        return "bruker_1r"
    if is_bruker_fid(path):
        return "bruker_fid"
    suffix = Path(path).suffix.lower()
    if suffix == ".mzml":
        return "mzml" if b"<mzML" in head or b"<indexedmzML" in head else None
    if suffix == ".xrdml":
        return "xrdml" if b"xrdMeasurements" in head else None
    if suffix == ".cdf":
        return "andi" if head[:3] == b"CDF" and _netcdf_head_is_andi(Path(path)) else None
    return None


def read_trace(path: Path) -> dict:
    path = Path(path)
    if path.stat().st_size > MAX_FILE_BYTES:
        raise ScienceError(f"{path.name} is larger than {MAX_FILE_BYTES // 1024 ** 3} GB")
    from engine.formats.scientific_files.bruker_fid import is_bruker_fid, read_bruker_fid

    suffix = path.suffix.lower()
    reader = read_bruker_1r if is_bruker_1r(path) else read_bruker_fid if is_bruker_fid(path) else \
        {".cdf": read_andi, ".mzml": read_mzml, ".xrdml": read_xrdml}.get(suffix)
    if reader is None:
        raise ScienceError(f"{path.name}: not an ANDI, mzML, XRDML or Bruker 1r / fid file")
    trace = reader(path)
    if trace["x"].size < 2:
        raise ScienceError(f"{path.name}: fewer than 2 points")
    return trace


def describe(path: Path, outputs: Path | None, plot_px: int) -> tuple[str, list[Path]]:
    from engine.formats.scientific_files.plot import line_plot, unique_output

    trace = read_trace(path)
    x, y = trace["x"], trace["y"]
    top = int(np.argmax(y))
    lines = [f"{trace['source']}: {path.name}",
             f"x: {trace['x_label']}, {float(x.min()):.4g} - {float(x.max()):.4g}; {x.size:,} points",
             f"y: {trace['y_label']}, {float(y.min()):.4g} - {float(y.max()):.4g}; highest at x = {float(x[top]):.4g}"]
    lines += [f"{key}: {value}" for key, value in list(trace["metadata"].items())[:12]]
    lines += [f"({note})" for note in trace["notes"]]
    lines.append("Peaks: chem_analyze peaks on this file" if trace["x_label"].startswith("chemical shift") else
                 "Peaks, areas, plates and resolution: chem_analyze chromatogram or peaks on this file")
    files: list[Path] = []
    if outputs is not None:
        stem = re.sub(r"[^\w\-]+", "_", path.stem)[:60] or "trace"
        target = line_plot(x, y, unique_output(outputs, f"{stem}_trace", ".png"), title=path.name,
                           xlabel=trace["x_label"], ylabel=trace["y_label"], width=int(plot_px),
                           height=max(300, int(plot_px) // 2))
        files.append(target)
        lines.append(f"Plot: {target}")
    return "\n".join(lines), files


def short_description(path: Path) -> str:
    trace = read_trace(path)
    x = trace["x"]
    return (f"{trace['source']}: {trace['x_label']} {float(x.min()):.4g}-{float(x.max()):.4g}, {x.size:,} points, "
            f"{trace['y_label']}")

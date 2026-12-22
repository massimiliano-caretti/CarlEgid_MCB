"""
Measured signals of the analytical laboratory, read from the user's files and measured with numpy.

  read_xy          two columns (or named columns) of a CSV / TSV / TXT (delimiter and decimal comma detected) or an
                   Excel sheet; spectra files (JCAMP-DX, OMNIC .spa, .spc, Bruker OPUS) through
                   engine/formats/scientific_files/spectra.py; ANDI .cdf chromatograms / TIC, mzML TIC and XRDML
                   diffractograms through engine/formats/scientific_files/instruments.py
  chromatogram     HPLC / GC trace (time, signal): baseline (linear between the two ends, or none), optional
                   moving-average smoothing, peaks by prominence, for each peak the retention time, height, area
                   (trapezoid between its boundaries), width at half height, plates N = 5.54 (tR / w½)², asymmetry
                   As (10 %) and USP tailing T (5 %), resolution to the previous peak Rs = 1.18 Δt / (w½1 + w½2),
                   retention factor and selectivity when t0 is given, area %; improvement hints from the numbers.
                   Check: the peak areas against the integral of the whole corrected trace (coverage).
  ir_spectrum      the infrared spectrum analysis CarlEgid already had (engine/formats/scientific_files/ftir.py): x in cm-1,
                   absorbance / transmittance recognised, prominence peaks and TENTATIVE group assignments
  peaks            generic peak list of any spectrum (UV-Vis λmax, Raman, fluorescence...)
  library_match    a spectrum against a folder of reference spectra (the user's library): both on the common x range,
                   optional SNV / first derivative, ranked by Pearson correlation and by the hit quality index
                   HQI = 100 (q·r)² / ((q·q)(r·r)); the two rankings' top hits are compared (check)
  msms_match       an MS/MS spectrum against an MSP (MassBank / NIST format) or MGF library: cosine similarity with a
                   m/z tolerance on square-root intensities, precursor filter; the top hit by the plain-intensity
                   cosine is the check
"""

from __future__ import annotations

import csv
import io
import math
import re
from pathlib import Path
from typing import Iterator, Sequence

import numpy as np
from engine.formats.common.budget import check_size

MAX_TABLE_BYTES = 64 * 1024 * 1024
MAX_LIBRARY_FILES = 5000
SPECTRUM_SUFFIXES = {".jdx", ".dx", ".jcamp", ".spa", ".spc", ".csv", ".txt", ".tsv", ".xy", ".dat", ".prn"}


class SignalError(ValueError):
    """A file or signal that cannot be measured as asked (the message says why)."""


# --------------------------------------------------------------------------- #
# Reading
# --------------------------------------------------------------------------- #

def _number(text: str, decimal_comma: bool) -> float | None:
    value = text.strip().strip('"')
    if decimal_comma:
        value = value.replace(".", "").replace(",", ".") if value.count(",") == 1 and "." in value else \
            value.replace(",", ".")
    try:
        number = float(value)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def _table_rows(path: Path) -> tuple[list[str], list[list[str]]]:
    check_size(path, MAX_TABLE_BYTES, SignalError, "{name} is larger than {mb} MB")
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook

        book = load_workbook(path, read_only=True, data_only=True)
        sheet = book.worksheets[0]
        rows = [["" if c is None else str(c) for c in row] for row in sheet.iter_rows(values_only=True)]
        book.close()
    else:
        text = path.read_text(encoding="utf-8", errors="replace")
        sample = "\n".join(text.splitlines()[:50])
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t |")
            delimiter = dialect.delimiter
        except csv.Error:
            delimiter = None
        if delimiter in (None, " "):
            rows = [re.split(r"[\s]+", line.strip()) for line in text.splitlines() if line.strip()]
        else:
            try:
                rows = [row for row in csv.reader(io.StringIO(text), delimiter=delimiter) if any(c.strip() for c in row)]
            except csv.Error as exc:             # a field over the csv limit, a NUL byte...
                raise SignalError(f"unreadable table: {exc}") from None
    header: list[str] = []
    body = []
    for row in rows:
        if not body and not header and not any(_number(c, False) is not None or _number(c, True) is not None
                                               for c in row[:2]):
            header = [c.strip() for c in row]
            continue
        body.append(row)
    return header, body


def read_xy(path: Path, x_column: str | int | None = None, y_column: str | int | None = None) -> dict:
    """{"x", "y", "x_label", "y_label", "source"} of a two-column table or a spectrum file."""
    path = Path(path)
    if not path.is_file():
        raise SignalError(f"file not found: {path}")
    if path.suffix.lower() in (".cdf", ".mzml", ".xrdml") or path.name == "1r":   # ANDI / mzML / XRDML / Bruker
        from engine.formats.scientific_files import ScienceError
        from engine.formats.scientific_files.instruments import read_trace

        try:
            trace = read_trace(path)
        except ScienceError as exc:
            raise SignalError(str(exc)) from exc
        return {"x": np.asarray(trace["x"], dtype=float), "y": np.asarray(trace["y"], dtype=float),
                "x_label": trace["x_label"], "y_label": trace["y_label"], "source": trace["source"]}
    if path.suffix.lower() in (".jdx", ".dx", ".jcamp", ".spa", ".spc") or re.fullmatch(r"\.\d+", path.suffix):
        from engine.formats.scientific_files.spectra import read_spectrum

        spectrum = read_spectrum(path)
        return {"x": np.asarray(spectrum.x, dtype=float), "y": np.asarray(spectrum.y, dtype=float),
                "x_label": spectrum.x_unit, "y_label": spectrum.y_unit, "source": spectrum.source,
                "spectrum": spectrum}
    header, body = _table_rows(path)
    decimal_comma = sum(1 for row in body[:50] for c in row if re.fullmatch(r"\s*-?\d+,\d+\s*", c)) > \
        sum(1 for row in body[:50] for c in row if re.fullmatch(r"\s*-?\d+\.\d+\s*", c))

    def index(column, default: int) -> int:
        if column is None:
            return default
        if isinstance(column, int) or str(column).isdigit():
            return int(column)
        lowered = [h.lower() for h in header]
        if str(column).lower() in lowered:
            return lowered.index(str(column).lower())
        raise SignalError(f"column {column!r} not found; columns: {', '.join(header) or 'no header'}")

    xi, yi = index(x_column, 0), index(y_column, 1)
    xs, ys = [], []
    for row in body:
        if max(xi, yi) >= len(row):
            continue
        x, y = _number(row[xi], decimal_comma), _number(row[yi], decimal_comma)
        if x is not None and y is not None:
            xs.append(x)
            ys.append(y)
    if len(xs) < 3:
        raise SignalError(f"fewer than 3 numeric rows in columns {xi} and {yi} of {path.name}")
    label = (lambda i: header[i] if i < len(header) else f"column {i}")
    return {"x": np.asarray(xs), "y": np.asarray(ys), "x_label": label(xi), "y_label": label(yi),
            "source": "table", "decimal_comma": decimal_comma}


# --------------------------------------------------------------------------- #
# Peaks
# --------------------------------------------------------------------------- #

def prominence(signal: np.ndarray, index: int) -> float:
    """Topographic prominence (as scipy.signal.peak_prominences defines it)."""
    height = signal[index]
    left = index
    left_min = height
    while left > 0 and signal[left - 1] <= height:
        left -= 1
        left_min = min(left_min, signal[left])
    right = index
    right_min = height
    while right < signal.size - 1 and signal[right + 1] <= height:
        right += 1
        right_min = min(right_min, signal[right])
    return float(height - max(left_min, right_min))


def find_peaks(y: np.ndarray, min_prominence: float) -> list[int]:
    peaks = []
    for i in range(1, y.size - 1):
        if y[i] > y[i - 1] and y[i] >= y[i + 1] and prominence(y, i) >= min_prominence:
            peaks.append(i)
    return peaks


def _crossing(x: np.ndarray, y: np.ndarray, apex: int, level: float, step: int) -> float | None:
    i = apex
    while 0 < i < y.size - 1 and y[i] > level:
        i += step
    if y[i] > level:
        return None
    j = i - step
    if y[j] == y[i]:
        return float(x[i])
    return float(x[i] + (level - y[i]) * (x[j] - x[i]) / (y[j] - y[i]))


def smooth(y: np.ndarray, window: int) -> np.ndarray:
    if window <= 1:
        return y
    window = int(window) | 1
    kernel = np.ones(window) / window
    padded = np.pad(y, window // 2, mode="edge")
    return np.convolve(padded, kernel, mode="valid")


def chromatogram(time: Sequence[float], signal: Sequence[float], baseline: str = "linear", smoothing: int = 1,
                 min_prominence_percent: float = 1.0, t0: float | None = None, max_peaks: int = 50) -> dict:
    x = np.asarray(time, dtype=float)
    y = np.asarray(signal, dtype=float)
    order = np.argsort(x)
    x, y = x[order], y[order]
    if x.size < 10:
        raise SignalError("a chromatogram needs at least 10 points")
    y = smooth(y, smoothing)
    if baseline == "linear":
        edge = max(3, x.size // 20)
        a, b = float(np.median(y[:edge])), float(np.median(y[-edge:]))
        xa, xb = float(np.median(x[:edge])), float(np.median(x[-edge:]))
        base = a + (b - a) * (x - xa) / (xb - xa)
        y = y - base
    elif baseline != "none":
        raise SignalError("baseline: linear | none")
    top = float(y.max())
    if top <= 0:
        raise SignalError("no signal above the baseline")
    indices = find_peaks(y, top * min_prominence_percent / 100)
    indices = sorted(sorted(indices, key=lambda i: -y[i])[:max_peaks])
    peaks = []
    for n, i in enumerate(indices):
        height = float(y[i])
        left_half, right_half = _crossing(x, y, i, height / 2, -1), _crossing(x, y, i, height / 2, 1)
        left_10, right_10 = _crossing(x, y, i, height / 10, -1), _crossing(x, y, i, height / 10, 1)
        left_5, right_5 = _crossing(x, y, i, height / 20, -1), _crossing(x, y, i, height / 20, 1)
        # integration bounds: down to 0.5 % of the height or to the valley towards the neighbouring peak
        lo = i
        while lo > 0 and y[lo - 1] < y[lo] and y[lo] > 0.005 * height:
            lo -= 1
        hi = i
        while hi < y.size - 1 and y[hi + 1] < y[hi] and y[hi] > 0.005 * height:
            hi += 1
        segment_x, segment_y = x[lo:hi + 1], np.clip(y[lo:hi + 1], 0, None)
        area = float(np.sum((segment_y[1:] + segment_y[:-1]) / 2 * np.diff(segment_x)))
        w_half = (right_half - left_half) if left_half is not None and right_half is not None else None
        peak = {"number": n + 1, "retention_time": float(x[i]), "height": height, "area": area,
                "width_half_height": w_half, "start": float(x[lo]), "end": float(x[hi])}
        if w_half:
            peak["plates_N"] = 5.54 * (x[i] / w_half) ** 2
        if left_10 is not None and right_10 is not None and x[i] > left_10:
            peak["asymmetry_As_10"] = (right_10 - x[i]) / (x[i] - left_10)
        if left_5 is not None and right_5 is not None and x[i] > left_5:
            peak["tailing_T_USP_5"] = (right_5 - left_5) / (2 * (x[i] - left_5))
        if t0:
            peak["retention_factor_k"] = (x[i] - t0) / t0
        peaks.append(peak)
    total = sum(p["area"] for p in peaks) or 1.0
    hints = []
    for previous, peak in zip(peaks, peaks[1:]):
        if previous.get("width_half_height") and peak.get("width_half_height"):
            peak["resolution_Rs"] = 1.18 * (peak["retention_time"] - previous["retention_time"]) / (
                previous["width_half_height"] + peak["width_half_height"])
            if peak["resolution_Rs"] < 1.5:
                hints.append(f"peaks {previous['number']}-{peak['number']}: Rs {peak['resolution_Rs']:.2f} < 1.5 (not "
                             "baseline-resolved): change selectivity (mobile phase / gradient slope, temperature, "
                             "stationary phase) or efficiency (longer column, smaller particles, lower flow)")
        if t0 and previous.get("retention_factor_k") and peak.get("retention_factor_k"):
            peak["selectivity_alpha"] = peak["retention_factor_k"] / previous["retention_factor_k"]
    for peak in peaks:
        peak["area_percent"] = 100 * peak["area"] / total
        if peak.get("tailing_T_USP_5", 1) > 2:
            hints.append(f"peak {peak['number']}: tailing T {peak['tailing_T_USP_5']:.2f} > 2 (secondary interactions, "
                         "column void, overload: check pH / buffer, sample load, the column)")
        if t0 and peak.get("retention_factor_k") is not None and peak["retention_factor_k"] < 1:
            hints.append(f"peak {peak['number']}: k < 1 (elutes near the void): weaker eluent")
    whole = float(np.sum((np.clip(y[1:], 0, None) + np.clip(y[:-1], 0, None)) / 2 * np.diff(x)))
    return {"peaks": peaks, "baseline": baseline, "smoothing_points": smoothing, "hints": hints,
            "notes": ["N, As and T from the half / 10 % / 5 % heights of the corrected trace (USP / Ph. Eur. "
                      "definitions); a co-eluting shoulder is not split"],
            "check": {"sum_of_peak_areas": sum(p["area"] for p in peaks), "integral_of_trace": whole,
                      "coverage": sum(p["area"] for p in peaks) / whole if whole else None,
                      "agrees": bool(whole) and sum(p["area"] for p in peaks) / whole > 0.8}}


def peak_list(x: Sequence[float], y: Sequence[float], min_prominence_percent: float = 3.0,
              max_peaks: int = 30) -> dict:
    xs, ys = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
    order = np.argsort(xs)
    xs, ys = xs[order], ys[order]
    span = float(np.ptp(ys)) or 1.0
    found = find_peaks(ys, span * min_prominence_percent / 100)
    found = sorted(found, key=lambda i: -prominence(ys, i))[:max_peaks]
    return {"peaks": [{"x": float(xs[i]), "y": float(ys[i]), "prominence": prominence(ys, i)}
                      for i in sorted(found)], "min_prominence_percent": min_prominence_percent}


def ir_spectrum(path: Path, max_peaks: int = 25) -> dict:
    """The infrared analysis of engine/formats/scientific_files/ftir.py on a spectrum file."""
    from engine.formats.scientific_files.ftir import analyse
    from engine.formats.scientific_files.spectra import read_spectrum

    spectrum = read_spectrum(Path(path))
    analysis = analyse(spectrum, max_peaks)
    return {"source": spectrum.source, "title": spectrum.title, "x_unit": analysis.x_unit, "x_note": analysis.x_note,
            "y_kind": analysis.y_kind, "y_note": analysis.y_note,
            "range": [float(analysis.x.min()), float(analysis.x.max())] if analysis.x.size else None,
            "points": int(analysis.x.size), "data_spacing": analysis.spacing, "resolution": analysis.resolution,
            "peaks": [{"position": p.wavenumber, "value": p.value, "prominence": p.prominence,
                       "tentative_assignments": p.assignments} for p in analysis.peaks],
            "notes": ["assignments are TENTATIVE (group frequencies): confirm with reference spectra"]}


# --------------------------------------------------------------------------- #
# Library matching
# --------------------------------------------------------------------------- #

def _prepare(x: np.ndarray, y: np.ndarray, grid: np.ndarray, preprocessing: str) -> np.ndarray:
    order = np.argsort(x)
    values = np.interp(grid, x[order], y[order])
    if preprocessing in ("snv", "derivative"):
        if preprocessing == "derivative":
            values = np.gradient(values, grid)
        sd = values.std()
        values = (values - values.mean()) / (sd if sd else 1.0)
    return values


def _scores(q: np.ndarray, r: np.ndarray) -> tuple[float, float]:
    qc, rc = q - q.mean(), r - r.mean()
    denominator = math.sqrt(float((qc * qc).sum() * (rc * rc).sum()))
    correlation = float((qc * rc).sum()) / denominator if denominator else 0.0
    dot = float((q * r).sum())
    hqi = 100 * dot * dot / float((q * q).sum() * (r * r).sum()) if (q * q).sum() and (r * r).sum() else 0.0
    return correlation, hqi


def library_match(query: Path, library: Path, preprocessing: str = "snv", top: int = 10, points: int = 2000) -> dict:
    """The query spectrum against every spectrum file of the library folder (recursively)."""
    q = read_xy(query)
    files = [p for p in sorted(Path(library).rglob("*")) if p.is_file() and
             (p.suffix.lower() in SPECTRUM_SUFFIXES or re.fullmatch(r"\.\d+", p.suffix))]
    if not files:
        raise SignalError(f"no spectrum files in {library}")
    if len(files) > MAX_LIBRARY_FILES:
        raise SignalError(f"more than {MAX_LIBRARY_FILES} files in the library folder: point to a sub-folder")
    results, skipped = [], []
    for path in files:
        if path.resolve() == Path(query).resolve():
            continue
        try:
            ref = read_xy(path)
        except Exception as exc:                                     # one unreadable file never stops the search
            skipped.append(f"{path.name}: {exc}")
            continue
        low = max(float(q["x"].min()), float(ref["x"].min()))
        high = min(float(q["x"].max()), float(ref["x"].max()))
        q_span = float(np.ptp(q["x"])) or 1.0
        if high <= low or (high - low) / q_span < 0.5:
            skipped.append(f"{path.name}: x ranges overlap less than half of the query")
            continue
        grid = np.linspace(low, high, points)
        corr, hqi = _scores(_prepare(q["x"], q["y"], grid, preprocessing),
                            _prepare(ref["x"], ref["y"], grid, preprocessing))
        results.append({"file": str(path), "name": path.stem, "correlation": corr, "hqi": hqi,
                        "overlap": [low, high]})
    by_corr = sorted(results, key=lambda r: -r["correlation"])
    by_hqi = sorted(results, key=lambda r: -r["hqi"])
    return {"query": str(query), "preprocessing": preprocessing, "hits": by_corr[:top], "compared": len(results),
            "skipped": skipped[:20],
            "notes": ["a library hit is a candidate, not an identification: check the bands / peaks that differ and "
                      "the measuring conditions (ATR vs transmission, solvent, resolution)"],
            "check": {"top_by_hqi": by_hqi[0]["name"] if by_hqi else None,
                      "agrees": bool(by_corr) and by_corr[0]["name"] == by_hqi[0]["name"]}}


def _msp_spectra(path: Path) -> Iterator[dict]:
    record: dict = {}
    peaks: list[tuple[float, float]] = []
    reading = False
    with open(path, encoding="utf-8", errors="replace") as handle:
        for raw in handle:
            line = raw.strip()
            if not line:
                if record or peaks:
                    yield {**record, "peaks": peaks}
                record, peaks, reading = {}, [], False
                continue
            if reading:
                for pair in re.findall(r"([\d.]+)[\s:,]+([\d.eE+-]+)", line):
                    peaks.append((float(pair[0]), float(pair[1])))
                continue
            key, _, value = line.partition(":")
            key = key.strip().lower()
            if key in ("num peaks", "num_peaks"):
                reading = True
            elif key in ("name", "precursormz", "precursor_mz", "formula", "inchikey", "accession", "db#",
                         "precursor_type", "ion_mode"):
                record[key.replace("_", "")] = value.strip()
    if record or peaks:
        yield {**record, "peaks": peaks}


def _mgf_spectra(path: Path) -> Iterator[dict]:
    record: dict = {}
    peaks: list[tuple[float, float]] = []
    inside = False
    with open(path, encoding="utf-8", errors="replace") as handle:
        for raw in handle:
            line = raw.strip()
            if line == "BEGIN IONS":
                record, peaks, inside = {}, [], True
            elif line == "END IONS":
                inside = False
                yield {**record, "peaks": peaks}
            elif inside and "=" in line:
                key, _, value = line.partition("=")
                key = key.lower()
                if key == "title":
                    record["name"] = value
                elif key == "pepmass":
                    record["precursormz"] = value.split()[0]
                else:
                    record[key] = value
            elif inside and line and line[0].isdigit():
                parts = line.split()
                if len(parts) >= 2:
                    peaks.append((float(parts[0]), float(parts[1])))


def spectra_of(path: Path) -> Iterator[dict]:
    suffix = Path(path).suffix.lower()
    if suffix == ".mgf":
        return _mgf_spectra(path)
    if suffix in (".msp", ".txt"):
        return _msp_spectra(path)
    if suffix == ".mzml":                                         # the MS/MS spectra of an mzML run
        from engine.formats.scientific_files.instruments import mzml_spectra
        return mzml_spectra(path)
    raise SignalError("MS/MS spectra: .msp (MassBank / NIST text), .mgf or .mzML")


def cosine(query: Sequence[tuple[float, float]], reference: Sequence[tuple[float, float]], tolerance: float = 0.01,
           power: float = 0.5) -> tuple[float, int]:
    """Greedy cosine: peak pairs within the m/z tolerance, the largest products first, each peak used once."""
    if not query or not reference:
        return 0.0, 0
    q = [(mz, inten ** power) for mz, inten in query if inten > 0]
    r = [(mz, inten ** power) for mz, inten in reference if inten > 0]
    pairs = []
    r_mz = np.array([mz for mz, _ in r])
    for i, (mz, qi) in enumerate(q):
        for j in np.flatnonzero(np.abs(r_mz - mz) <= tolerance):
            pairs.append((qi * r[j][1], i, int(j)))
    pairs.sort(reverse=True)
    used_q, used_r, total, matched = set(), set(), 0.0, 0
    for product, i, j in pairs:
        if i in used_q or j in used_r:
            continue
        used_q.add(i)
        used_r.add(j)
        total += product
        matched += 1
    norm = math.sqrt(sum(v * v for _, v in q) * sum(v * v for _, v in r))
    return (total / norm if norm else 0.0), matched


def msms_match(query_peaks: Sequence[Sequence[float]], library: Path, tolerance: float = 0.01,
               precursor_mz: float | None = None, precursor_tolerance: float = 0.02, top: int = 10,
               min_matched: int = 3) -> dict:
    query = [(float(p[0]), float(p[1])) for p in query_peaks]
    if len(query) < 2:
        raise SignalError("the query needs at least 2 peaks (m/z, intensity)")
    hits, compared = [], 0
    for spectrum in spectra_of(Path(library)):
        if precursor_mz is not None:
            try:
                if abs(float(spectrum.get("precursormz") or "nan") - precursor_mz) > precursor_tolerance:
                    continue
            except ValueError:
                continue
        compared += 1
        score, matched = cosine(query, spectrum["peaks"], tolerance)
        if matched >= min_matched:
            plain, _ = cosine(query, spectrum["peaks"], tolerance, power=1.0)
            hits.append({"name": spectrum.get("name", ""), "precursor_mz": spectrum.get("precursormz"),
                         "formula": spectrum.get("formula"), "inchikey": spectrum.get("inchikey"),
                         "accession": spectrum.get("accession") or spectrum.get("db#"), "cosine": score,
                         "cosine_plain": plain, "matched_peaks": matched})
    by_score = sorted(hits, key=lambda h: -h["cosine"])
    by_plain = sorted(hits, key=lambda h: -h["cosine_plain"])
    return {"library": str(library), "compared": compared, "hits": by_score[:top], "tolerance_mz": tolerance,
            "notes": ["cosine on square-root intensities; a score above about 0.7 with several matched peaks is a "
                      "candidate (MSI level 2), not a confirmed identity without a reference standard"],
            "check": {"top_by_plain_cosine": by_plain[0]["name"] if by_plain else None,
                      "agrees": bool(by_score) and by_score[0]["name"] == by_plain[0]["name"]}}

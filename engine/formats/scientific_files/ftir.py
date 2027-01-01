"""
What an infrared spectrum says, measured on its values (engine/formats/scientific_files/spectra.py reads the files):

  units         x as wavenumbers in cm-1 (micrometres and nanometres converted: 10^4 / um, 10^7 / nm); y as
                absorbance-like (bands point up: absorbance, Kubelka-Munk, log(1/R), ATR) or transmittance-like
                (bands point down: transmittance, reflectance; % or fraction), from the unit the file states or,
                when it states none, from the values (a baseline near 100 or near 1 with dips = transmittance)
  range, points, resolution (stated by the file) or data spacing (measured), and the peak table:
  peaks         local maxima of the band signal (y, or its mirror for transmittance) over a window of about 4 cm-1,
                with their topographic prominence (height above the higher of the two lowest points reached before
                a higher peak on each side, as scipy.signal.peak_prominences defines it); kept when the prominence
                is at least PROMINENCE_SHARE of the signal range, the most prominent max_peaks, listed by wavenumber
  assignments   TENTATIVE: the bands of a small built-in table of common group frequencies whose range holds the
                peak (narrowest range first). Group frequencies overlap and shift with the environment: they are
                hints for a chemist, not an identification.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np

from engine.formats.scientific_files.spectra import Spectrum

PROMINENCE_SHARE = 0.03
MAX_CANDIDATES = 400
WINDOW_CM = 4.0
# (low, high cm-1, assignment): common mid-infrared group frequencies (standard IR correlation tables)
BANDS = (
    (3200, 3650, "O-H stretch (alcohols, phenols, water; broad when H-bonded)"),
    (3300, 3500, "N-H stretch (amines, amides)"),
    (3260, 3330, "≡C-H stretch (terminal alkyne)"),
    (2500, 3300, "O-H stretch of carboxylic acids (very broad)"),
    (3000, 3100, "=C-H stretch (alkene, aromatic)"),
    (2850, 3000, "C-H stretch (alkyl CH2 / CH3)"),
    (2690, 2850, "C-H stretch of aldehydes (Fermi doublet)"),
    (2300, 2380, "CO2 (often atmospheric, from the background)"),
    (2210, 2260, "C≡N stretch (nitriles)"),
    (2100, 2260, "C≡C stretch (alkynes)"),
    (1760, 1820, "C=O stretch (anhydrides, acid halides)"),
    (1735, 1750, "C=O stretch (esters)"),
    (1700, 1725, "C=O stretch (ketones, carboxylic acids)"),
    (1720, 1740, "C=O stretch (aldehydes)"),
    (1600, 1700, "amide I (C=O stretch of the peptide bond)"),
    (1620, 1680, "C=C stretch (alkenes)"),
    (1590, 1650, "H-O-H bend (water)"),
    (1450, 1600, "C=C stretch of aromatic rings"),
    (1510, 1580, "amide II (N-H bend + C-N stretch)"),
    (1500, 1560, "NO2 asymmetric stretch"),
    (1430, 1470, "CH2 / CH3 bend (scissoring)"),
    (1370, 1390, "CH3 symmetric bend (umbrella)"),
    (1220, 1320, "amide III / C-N stretch"),
    (1000, 1300, "C-O stretch (alcohols, esters, ethers)"),
    (1080, 1260, "P=O / PO2- stretch (phosphates, nucleic acids, phospholipids)"),
    (1000, 1130, "Si-O-Si stretch (silicates, silicones)"),
    (1000, 1200, "C-O-C / C-O stretch of carbohydrates"),
    (1100, 1200, "C-F stretch / S=O stretch (sulfonates)"),
    (650, 1000, "=C-H out-of-plane bend (alkenes, aromatic substitution)"),
    (550, 850, "C-Cl stretch"),
)
X_WAVENUMBER = re.compile(r"1/cm|cm-1|cm\^-1|cm⁻¹|cm\*\*-1|wavenumber|raman shift", re.IGNORECASE)
X_MICRON = re.compile(r"micro|\bum\b|µm|μm", re.IGNORECASE)
X_NANO = re.compile(r"nano|\bnm\b", re.IGNORECASE)
Y_TRANSMITTANCE = re.compile(r"transmit|%t\b|\bt\b|reflect|%r\b|single beam|percent", re.IGNORECASE)
Y_ABSORBANCE = re.compile(r"absorb|\babs\b|\ba\b|\bau\b|kubelka|log\s*\(?1/r|\batr\b|optical density|\bod\b",
                          re.IGNORECASE)


@dataclass
class Peak:
    wavenumber: float
    value: float
    prominence: float
    assignments: list[str] = field(default_factory=list)


@dataclass
class Analysis:
    x: np.ndarray                          # cm-1 when converted
    y: np.ndarray
    x_unit: str
    x_note: str
    y_kind: str                            # absorbance | transmittance | unknown
    y_label: str
    y_note: str
    spacing: float
    resolution: float | None
    peaks: list[Peak]


def wavenumbers(spectrum: Spectrum) -> tuple[np.ndarray, str, str]:
    unit = spectrum.x_unit or ""
    x = np.asarray(spectrum.x, dtype=float)
    if X_WAVENUMBER.search(unit):
        return x, "cm-1", "stated by the file"
    if X_MICRON.search(unit) and np.all(x > 0):
        return 1e4 / x, "cm-1", "converted from micrometres"
    if X_NANO.search(unit) and np.all(x > 0):
        return 1e7 / x, "cm-1", "converted from nanometres"
    finite = x[np.isfinite(x)]
    if unit.strip() == "" and finite.size and 200 <= finite.min() and finite.max() <= 8000:
        return x, "cm-1", "assumed from the range (no unit in the file)"
    return x, unit or "unknown", "not wavenumbers"


def y_kind(spectrum: Spectrum, y: np.ndarray) -> tuple[str, str, str]:
    """(absorbance | transmittance, the label, how it was decided)."""
    unit = spectrum.y_unit or ""
    if Y_ABSORBANCE.search(unit):
        return "absorbance", unit, "stated by the file"
    if Y_TRANSMITTANCE.search(unit):
        return "transmittance", unit, "stated by the file"
    finite = y[np.isfinite(y)]
    if finite.size:
        top, median = float(np.percentile(finite, 99)), float(np.median(finite))
        if 50 < top <= 110 and median > 0.6 * top:
            return "transmittance", "transmittance % (detected)", "detected from the values (baseline near 100 with dips)"
        if 0.5 < top <= 1.1 and median > 0.6 * top and finite.min() >= -0.05:
            return "transmittance", "transmittance (detected)", "detected from the values (baseline near 1 with dips)"
    return "absorbance", (unit or "absorbance (detected)"), "detected from the values (bands point up)"


def _prominence(signal: np.ndarray, index: int) -> float:
    height = signal[index]
    left_higher = np.flatnonzero(signal[:index] > height)
    right_higher = np.flatnonzero(signal[index + 1:] > height)
    left_start = left_higher[-1] + 1 if left_higher.size else 0
    right_end = index + 1 + right_higher[0] if right_higher.size else signal.size
    left_min = signal[left_start:index + 1].min()
    right_min = signal[index:right_end].min()
    return float(height - max(left_min, right_min))


def rolling_max(values: np.ndarray, width: int) -> np.ndarray:
    """max(values[i:i + width]) for every i, in O(n log width) (a window of thousands of points on millions of them,
    e.g. a high-resolution spectrum, stays fast: the naive sliding window would be n x width)."""
    count = values.size - width + 1
    if count <= 0:
        return np.array([values.max()]) if values.size else values
    current, length = values, 1
    while 2 * length <= width:
        current = np.maximum(current[:-length], current[length:])     # max over windows of 2 x length
        length *= 2
    return np.maximum(current[:count], current[width - length:width - length + count])


def find_peaks(x: np.ndarray, signal: np.ndarray, max_peaks: int) -> list[tuple[int, float]]:
    """(index, prominence) of the most prominent peaks of `signal` (bands pointing up)."""
    good = np.isfinite(signal)
    if good.sum() < 5:
        return []
    signal = np.where(good, signal, np.nanmin(signal[good]))
    spacing = float(np.median(np.abs(np.diff(x)))) if x.size > 1 else 1.0
    half = max(1, int(round(WINDOW_CM / 2 / spacing))) if spacing > 0 else 1
    padded = np.pad(signal, half, mode="edge")
    local_max = rolling_max(padded, 2 * half + 1)
    candidates = np.flatnonzero((signal >= local_max) & (signal > np.roll(signal, 1)))
    candidates = candidates[(candidates > 0) & (candidates < signal.size - 1)]
    if candidates.size > MAX_CANDIDATES:
        candidates = candidates[np.argsort(signal[candidates])[::-1][:MAX_CANDIDATES]]
    span = float(signal.max() - signal.min()) or 1.0
    found = [(int(i), _prominence(signal, int(i))) for i in candidates]
    found = [item for item in found if item[1] >= PROMINENCE_SHARE * span]
    found.sort(key=lambda item: -item[1])
    return found[:max_peaks]


def assignments(wavenumber: float) -> list[str]:
    matches = [(high - low, text) for low, high, text in BANDS if low <= wavenumber <= high]
    return [text for _, text in sorted(matches)[:3]]


def analyse(spectrum: Spectrum, max_peaks: int = 25) -> Analysis:
    x, x_unit, x_note = wavenumbers(spectrum)
    y = np.asarray(spectrum.y, dtype=float)
    order = np.argsort(x)
    x, y = x[order], y[order]
    kind, label, note = y_kind(spectrum, y)
    signal = -y if kind == "transmittance" else y
    spacing = float(np.median(np.abs(np.diff(x)))) if x.size > 1 else 0.0
    peaks = []
    for index, prominence in find_peaks(x, signal, max_peaks):
        position = float(x[index])
        peaks.append(Peak(position, float(y[index]), prominence,
                          assignments(position) if x_unit == "cm-1" else []))
    peaks.sort(key=lambda p: -p.wavenumber)
    return Analysis(x=x, y=y, x_unit=x_unit, x_note=x_note, y_kind=kind, y_label=label, y_note=note, spacing=spacing,
                    resolution=spectrum.resolution, peaks=peaks)


def peak_table(analysis: Analysis) -> list[str]:
    if not analysis.peaks:
        return ["Peaks: none above the prominence threshold"]
    unit = "cm-1" if analysis.x_unit == "cm-1" else analysis.x_unit
    lines = [f"Peaks ({len(analysis.peaks)}, prominence >= {PROMINENCE_SHARE:.0%} of the signal range; "
             f"{'dips of the transmittance' if analysis.y_kind == 'transmittance' else 'maxima'}):",
             f"  #  position ({unit})  value  prominence  tentative assignment"]
    for number, peak in enumerate(analysis.peaks, 1):
        guess = "; ".join(peak.assignments) or "-"
        lines.append(f"  {number:>2}  {peak.wavenumber:9.1f}  {peak.value:.4g}  {peak.prominence:.3g}  {guess}")
    if any(p.assignments for p in analysis.peaks):
        lines.append("Assignments are TENTATIVE (common group frequencies only; bands overlap and shift with the "
                     "sample): confirm them against reference spectra.")
    return lines

"""
A raw Bruker TopSpin 1D FID (<expno>/fid with acqus next to it) made into a spectrum without any library beyond
numpy (nmrglue would be a new dependency):

  read     TD values (real and imaginary interleaved), int32 (DTYPA 0) or float64 (DTYPA 2), byte order BYTORDA
           (0 little-endian); the file may be padded to 1024 bytes. Complex acquisitions only (AQ_mod 1 qsim or
           3 DQD, or unset): AQ_mod 0 (qf) and 2 (qseq) are refused with the reason
  delay    the digital filter's group delay GRPDLY (points) removed exactly, as a linear phase in the spectrum
           (exp(2 pi i k D / N)); DIGMOD 0 = no digital filter. A file without GRPDLY (older DSP firmware) is shown
           as a MAGNITUDE spectrum, said in the notes: peak positions are right, the phase is not known
  window   exponential line broadening LB (Hz) from pdata/1/procs when there, else none
  size     zero-filled to SI of pdata/1/procs when there, else the next power of two above twice the points
  phase    zero order from the first point of the delay-free FID (the angle of the spectrum's sum), then the zero
           and first order from the phases of the strongest lines (each the angle of its window's sum, a weighted
           straight line across the width): what is left after the delay is a small linear phase. Automatic,
           said in the notes, to check against TopSpin's own 1r
  axis     ppm = (SFO1 x 1e6 + f - SF x 1e6) / SF, f the offset from the carrier in Hz, SF from procs (the
           referenced frequency) else BF1; drawn high to low like TopSpin (positive offsets are higher shifts,
           the convention nmrglue's Bruker examples follow: FFT, then reversed)

Written to the published layout (TopSpin's parameter documentation, the layout nmrglue reads) and checked on
synthetic FIDs: no raw FID of a real instrument was available. A 2D "ser" is not read.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

from engine.formats.scientific_files import ScienceError

MAX_POINTS = 1 << 21                      # complex points after zero filling
MAX_LINES = 12                            # lines whose phases fit the zero and first order
LINE_FLOOR = 0.05                         # ...each at least this share of the highest


def is_bruker_fid(path: Path) -> bool:
    path = Path(path)
    return path.name == "fid" and (path.parent / "acqus").is_file()


def _number(params: dict, key: str, default: float | None = None) -> float:
    value = params.get(key)
    if value is None:
        if default is None:
            raise ScienceError(f"acqus lacks {key}")
        return float(default)
    try:
        return float(value)
    except ValueError:
        raise ScienceError(f"acqus garbles {key}: {value!r}") from None


def read_fid(path: Path, acqus: dict) -> np.ndarray:
    """The complex FID of a 1D experiment (padding dropped)."""
    td = int(_number(acqus, "TD"))
    kind, order = int(_number(acqus, "DTYPA", 0)), int(_number(acqus, "BYTORDA", 0))
    mode = int(_number(acqus, "AQ_mod", 3))
    if mode in (0, 2):
        raise ScienceError(f"{path.name}: AQ_mod {mode} ({'qf' if mode == 0 else 'qseq'}) is a real acquisition: "
                           "only complex FIDs (qsim, DQD) are read; process it in TopSpin")
    if kind not in (0, 2) or td < 4:
        raise ScienceError(f"{path.name}: unsupported acqus values (DTYPA {kind}, TD {td})")
    dtype = np.dtype(("<" if order == 0 else ">") + ("i4" if kind == 0 else "f8"))
    values = path.stat().st_size // dtype.itemsize
    block = 1024 // dtype.itemsize                      # one FID is padded to whole 1024-byte blocks
    if not td <= values <= -(-td // block) * block:
        raise ScienceError(f"{path.name}: {values:,} values for TD {td:,} (a 2D / pseudo-2D file, or fid and "
                           "acqus do not belong together)")
    raw = np.fromfile(path, dtype=dtype, count=td - td % 2).astype(float)
    return raw[0::2] + 1j * raw[1::2]


def _peak_windows(magnitude: np.ndarray) -> list[slice]:
    """
    Windows around the strongest lines (up to MAX_LINES), greedily from the highest: each spans its line down to a
    quarter of its height, doubled; a later line is taken only outside the windows already taken (noise wiggles on
    a line's flank are not lines of their own).
    """
    floor = LINE_FLOOR * float(magnitude.max())
    span = max(64, magnitude.size // 16)                # a line is never wider than this
    taken = np.zeros(magnitude.size, dtype=bool)
    windows: list[slice] = []
    for peak in np.argsort(-magnitude)[:MAX_LINES * 64]:
        if magnitude[peak] < floor or len(windows) == MAX_LINES:
            break
        if taken[peak]:
            continue
        quarter, start = magnitude[peak] / 4, max(0, peak - span)
        below = np.flatnonzero(magnitude[start:peak] <= quarter)
        above = np.flatnonzero(magnitude[peak:peak + span] <= quarter)
        left = start + int(below[-1]) if below.size else start
        right = peak + (int(above[0]) if above.size else span)
        width = max(right - left, 4)
        window = slice(max(0, peak - width), min(magnitude.size, peak + width + 1))
        if taken[window].any():                         # overlaps a stronger line: a blend, left out
            taken[window] = True
            continue
        taken[window] = True
        windows.append(window)
    return windows


def auto_phase(spectrum: np.ndarray) -> tuple[np.ndarray, float, float]:
    """
    (phased spectrum, ph0, ph1 in degrees; ph1 across the whole width, pivot at the centre). The phase of each strong
    line is the angle of its window's sum (the dispersive half is odd and cancels); a weighted straight line through
    those phases, started from the zero order of the whole sum and refined on wrapped residuals, gives ph0 and ph1.
    """
    ramp = np.arange(spectrum.size) / spectrum.size - 0.5
    ph0, ph1 = float(np.angle(np.sum(spectrum))), 0.0               # radians: the phase OF the data
    windows = _peak_windows(np.abs(spectrum))
    sums = np.array([np.sum(spectrum[window]) for window in windows])
    centres = np.array([(w.start + w.stop - 1) / 2 / spectrum.size - 0.5 for w in windows])
    if len(sums) >= 2 and float(np.ptp(centres)) > 0.05:
        angles, weights = np.angle(sums), np.abs(sums)
        design = np.stack([np.ones_like(centres), centres], axis=1) * weights[:, None]
        for _ in range(4):
            residual = np.angle(np.exp(1j * (angles - ph0 - ph1 * centres)))
            step = np.linalg.lstsq(design, residual * weights, rcond=None)[0]
            ph0, ph1 = ph0 + float(step[0]), ph1 + float(step[1])
        if abs(ph1) > np.pi:                                         # more than half a turn: not a residual delay
            ph0, ph1 = float(np.angle(np.sum(spectrum))), 0.0
    phased = spectrum * np.exp(-1j * (ph0 + ph1 * ramp))
    return phased, float((np.degrees(-ph0) + 180.0) % 360.0 - 180.0), float(np.degrees(-ph1))


def read_bruker_fid(path: Path) -> dict:
    from engine.formats.scientific_files.instruments import bruker_parameters

    path = Path(path)
    acqus = bruker_parameters(path.parent / "acqus")
    if (path.parent / "acqu2s").is_file():
        raise ScienceError(f"{path.name}: a 2D experiment (acqu2s next to it): only 1D FIDs are read")
    width, observe = _number(acqus, "SW_h"), _number(acqus, "SFO1")
    base = _number(acqus, "BF1", observe)
    if width <= 0 or observe <= 0:
        raise ScienceError(f"{path.name}: unsupported acqus values (SW_h {width}, SFO1 {observe})")
    fid = read_fid(path, acqus)
    procs = bruker_parameters(path.parent / "pdata" / "1" / "procs")
    reference = float(procs.get("SF") or 0) or base
    broadening = float(procs.get("LB") or 0)
    size = int(float(procs.get("SI") or 0))
    if size < fid.size:
        size = 1 << int(np.ceil(np.log2(2 * fid.size)))
    size = min(size, MAX_POINTS)
    delay = _number(acqus, "GRPDLY", -1)
    filtered = int(_number(acqus, "DIGMOD", 1)) != 0
    known = delay >= 0 or not filtered
    delay = max(delay, 0.0) if known else 0.0
    points = np.arange(fid.size)
    window = np.exp(-np.pi * max(broadening, 0.0) * np.clip(points - delay, 0, None) / width)
    spectrum = np.fft.fftshift(np.fft.fft(fid[:size] * window[:size], size))
    index = np.arange(size) - size // 2                 # signed frequency index after the shift
    notes = []
    if known:
        spectrum = spectrum * np.exp(2j * np.pi * index * delay / size)
        phased, ph0, ph1 = auto_phase(spectrum)
        y = phased.real
        notes.append(f"processed by CarlEgid from the raw FID: digital-filter delay {delay:g} points removed, "
                     f"LB {broadening:g} Hz, {size:,} points, automatic phase ph0 {ph0:.1f}°, ph1 {ph1:.1f}° "
                     "(from the lines): check it against TopSpin's processed 1r when there is one")
    else:
        y = np.abs(spectrum)
        notes.append("magnitude spectrum: the FID has no GRPDLY (older DSP firmware), so its digital-filter delay "
                     "and phase are not known here; peak positions are right, line shapes are broader")
    frequency = index * width / size                    # Hz from the carrier
    ppm = (observe * 1e6 + frequency - reference * 1e6) / reference
    if (path.parent / "pdata" / "1" / "1r").is_file():
        notes.append("TopSpin's processed spectrum is pdata/1/1r next to it")
    meta = {"nucleus": acqus.get("NUC1", ""), "spectrometer frequency (MHz)": f"{observe:g}",
            "spectral width (Hz)": f"{width:g}", "points": f"{fid.size:,} complex", "solvent": acqus.get("SOLVENT", ""),
            "pulse program": acqus.get("PULPROG", "")}
    return {"x": ppm[::-1].copy(), "y": y[::-1].copy(), "x_label": "chemical shift (ppm)", "y_label": "intensity",
            "source": "Bruker TopSpin raw 1D FID (fid + acqus)",
            "metadata": {key: value for key, value in meta.items() if value}, "notes": notes}

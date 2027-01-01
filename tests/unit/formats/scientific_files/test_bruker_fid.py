"""
Raw Bruker TopSpin 1D FIDs (engine/formats/scientific_files/bruker_fid.py; I181, the chemistry row of
docs/AGENT_REVIEW_2026-10-10.md), on experiment folders written here to the published layout (<expno>/acqus +
fid, optionally pdata/1/procs):

  - a synthetic FID of three decaying lines behind a digital filter delay (GRPDLY) and a phase error becomes an
    absorption spectrum: the lines are found at their ppm by chem_analyze's peak list, the real part has no
    deep negative lobes (the automatic phase found the zero order; the first order too when the delay is off by
    a fraction of a point), int32 little-endian and float64 big-endian give the same spectrum;
  - the axis follows SF of pdata/1/procs (the referenced frequency) when there, else BF1;
  - a FID without GRPDLY is a magnitude spectrum, said in the notes; inspect_file's family is "instrument";
  - a fid without acqus is not claimed; a real (qseq) acquisition, a 2D folder and a size mismatch are refused.
"""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pytest

from engine.formats.scientific_files import ScienceError, instruments
from engine.formats.scientific_files.describe import describe
from engine.formats.scientific_files.detect import science_family

POINTS, SW_H, BF1, O1, DELAY = 8192, 6000.0, 400.13, 1850.0, 67.984
LINES = ((7.26, 1.0), (3.65, 0.6), (1.25, 0.8))            # ppm, amplitude


def fid(delay: float = DELAY, phase_deg: float = 73.0, reference: float = BF1) -> np.ndarray:
    times = (np.arange(POINTS) - delay) / SW_H
    signal = np.zeros(POINTS, dtype=complex)
    for ppm, amplitude in LINES:
        offset = ppm * reference + (reference - BF1) * 1e6 - O1          # Hz from the carrier SFO1
        signal += amplitude * np.exp(2j * np.pi * offset * times - np.abs(times) / 0.3)
    return signal * np.exp(1j * np.radians(phase_deg))


def experiment(root: Path, kind: int = 0, order: int = 0, delay: float | None = DELAY, data: np.ndarray | None = None,
               extra: str = "", procs: str | None = None) -> Path:
    root.mkdir(parents=True)
    grpdly = f"##$GRPDLY= {delay}\n" if delay is not None else ""
    (root / "acqus").write_text(
        f"##TITLE= Parameter file, TopSpin\n##$AQ_mod= 3\n##$BF1= {BF1}\n##$BYTORDA= {order}\n##$DECIM= 1666\n"
        f"##$DIGMOD= 1\n##$DTYPA= {kind}\n{grpdly}##$NUC1= <1H>\n##$O1= {O1}\n##$PULPROG= <zg30>\n"
        f"##$SFO1= {BF1 + O1 * 1e-6}\n##$SOLVENT= <CDCl3>\n##$SW_h= {SW_H}\n##$TD= {2 * POINTS}\n{extra}##END=\n",
        encoding="latin-1")
    values = data if data is not None else fid()
    interleaved = np.empty(2 * values.size)
    interleaved[0::2], interleaved[1::2] = values.real, values.imag
    if kind == 0:
        raw = np.round(interleaved * 2e6).astype(("<" if order == 0 else ">") + "i4")
    else:
        raw = (interleaved * 2e6).astype(("<" if order == 0 else ">") + "f8")
    (root / "fid").write_bytes(raw.tobytes())
    if procs is not None:
        (root / "pdata" / "1").mkdir(parents=True)
        (root / "pdata" / "1" / "procs").write_text(f"##TITLE= Parameter file\n{procs}##END=\n", encoding="latin-1")
    return root / "fid"


def phases(trace: dict) -> tuple[float, float]:
    found = re.search(r"ph0 (-?[\d.]+)°, ph1 (-?[\d.]+)°", trace["notes"][0])
    return float(found.group(1)), float(found.group(2))


def peaks(trace: dict, count: int = 3) -> list[float]:
    from engine.domains.science.chemistry import signals

    found = signals.peak_list(trace["x"], trace["y"])["peaks"]
    return sorted(round(p["x"], 3) for p in sorted(found, key=lambda p: -p["y"])[:count])


def test_a_delayed_dephased_fid_becomes_an_absorption_spectrum(tmp_path):
    trace = instruments.read_trace(experiment(tmp_path / "a"))
    assert trace["x_label"] == "chemical shift (ppm)" and trace["x"][0] > trace["x"][-1]      # high to low
    assert peaks(trace) == pytest.approx(sorted(p for p, _ in LINES), abs=0.003)
    y = trace["y"]
    assert y.min() > -0.03 * y.max()                                   # phased: no dispersive lobes
    assert "automatic phase" in trace["notes"][0] and "67.984 points" in trace["notes"][0]
    assert phases(trace) == pytest.approx((-73.0, 0.0), abs=2.0)      # the planted error, undone
    big_float = instruments.read_trace(experiment(tmp_path / "b", kind=2, order=1))
    assert big_float["y"] / big_float["y"].max() == pytest.approx(y / y.max(), abs=1e-4)


def test_first_order_error_is_refined(tmp_path):
    # the data's delay is 0.15 points longer than GRPDLY says: a first-order error of 54 degrees across the width
    path = experiment(tmp_path / "a", data=fid(delay=DELAY + 0.15, phase_deg=-140.0))
    trace = instruments.read_trace(path)
    assert trace["y"].min() > -0.05 * trace["y"].max()
    assert phases(trace) == pytest.approx((140.0, 54.0), abs=3.0)
    assert peaks(trace) == pytest.approx(sorted(p for p, _ in LINES), abs=0.003)


def test_axis_follows_the_referenced_frequency_and_procs(tmp_path):
    sf = BF1 + 20e-6                                        # SR = 20 Hz
    path = experiment(tmp_path / "a", data=fid(reference=sf), procs=f"##$SF= {sf}\n##$SI= 32768\n##$LB= 0.3\n")
    trace = instruments.read_trace(path)
    assert trace["x"].size == 32768 and "LB 0.3 Hz" in trace["notes"][0]
    assert peaks(trace) == pytest.approx(sorted(p for p, _ in LINES), abs=0.002)


def test_noise_does_not_move_the_phase(tmp_path):
    rng = np.random.default_rng(1)
    noisy = fid() + (rng.normal(size=POINTS) + 1j * rng.normal(size=POINTS)) * 0.02
    trace = instruments.read_trace(experiment(tmp_path / "a", data=noisy))
    assert phases(trace) == pytest.approx((-73.0, 0.0), abs=3.0)
    assert peaks(trace) == pytest.approx(sorted(p for p, _ in LINES), abs=0.003)


def test_without_grpdly_a_magnitude_spectrum(tmp_path):
    trace = instruments.read_trace(experiment(tmp_path / "a", delay=None))
    assert trace["y"].min() >= 0 and "magnitude spectrum" in trace["notes"][0]
    assert peaks(trace) == pytest.approx(sorted(p for p, _ in LINES), abs=0.003)


def test_family_and_description(tmp_path):
    from engine.core.settings import ScienceSettings

    path = experiment(tmp_path / "10")
    assert science_family(path) == "instrument"
    text, files = describe(path, ScienceSettings(), tmp_path / "outputs")
    assert "Bruker TopSpin raw 1D FID" in text and "nucleus: 1H" in text and "solvent: CDCl3" in text
    assert "automatic phase" in text and files and files[0].suffix == ".png"


def test_refusals(tmp_path):
    alone = tmp_path / "alone" / "fid"
    alone.parent.mkdir()
    alone.write_bytes(b"\0" * 64)
    assert science_family(alone) is None                       # no acqus next to it: not claimed
    qseq = experiment(tmp_path / "qseq", extra="##$AQ_mod= 2\n")
    qseq.parent.joinpath("acqus").write_text(
        qseq.parent.joinpath("acqus").read_text(encoding="latin-1").replace("##$AQ_mod= 3\n", ""), encoding="latin-1")
    with pytest.raises(ScienceError, match="qseq"):
        instruments.read_trace(qseq)
    two_d = experiment(tmp_path / "twod")
    (two_d.parent / "acqu2s").write_text("##END=\n")
    with pytest.raises(ScienceError, match="2D"):
        instruments.read_trace(two_d)
    longer = experiment(tmp_path / "long", data=np.concatenate([fid(), fid()]))
    with pytest.raises(ScienceError, match="TD"):
        instruments.read_trace(longer)

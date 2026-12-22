"""
Bruker TopSpin processed 1D NMR spectra (engine/formats/scientific_files/instruments.py read_bruker_1r; I181, the
chemistry row of docs/AGENT_REVIEW_2026-10-10.md), on experiment folders written here to the published layout
(<expno>/acqus, <expno>/pdata/<procno>/procs + 1r + title):

  - int32 little-endian scaled by 2^NC_proc and float64 big-endian give the same spectrum; the ppm axis runs from
    OFFSET down by SW_p / SF / SI per point, so planted peaks at 7.26 and 1.25 ppm are found there by chem_analyze's
    peak list;
  - the nucleus, solvent and title reach the description; inspect_file's family is "instrument";
  - a 1r without procs is not claimed; a 2D-sized file and garbled procs are refused with the reason.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from engine.formats.scientific_files import ScienceError, instruments
from engine.formats.scientific_files.describe import describe, short_description
from engine.formats.scientific_files.detect import science_family

SI, OFFSET, SW_P, SF = 8192, 12.0, 5600.0, 400.13


def spectrum() -> tuple[np.ndarray, np.ndarray]:
    ppm = OFFSET - np.arange(SI) * SW_P / SF / SI
    y = 1e6 * np.exp(-((ppm - 7.26) / 0.01) ** 2) + 4e5 * np.exp(-((ppm - 1.25) / 0.01) ** 2)
    return ppm, y


def experiment(root: Path, kind: int = 0, order: int = 0, nc_proc: int = -2, size: int = SI) -> Path:
    folder = root / "10" / "pdata" / "1"
    folder.mkdir(parents=True)
    (root / "10" / "acqus").write_text("##TITLE= Parameter file, TopSpin\n##$NUC1= <1H>\n##$SOLVENT= <CDCl3>\n"
                                       "##$PULPROG= <zg30>\n##$TD= 65536\n##END=\n", encoding="latin-1")
    (folder / "procs").write_text(
        f"##TITLE= Parameter file\n##$BYTORDP= {order}\n##$DTYPP= {kind}\n##$NC_proc= {nc_proc}\n"
        f"##$OFFSET= {OFFSET}\n##$SF= {SF}\n##$SI= {size}\n##$SW_p= {SW_P}\n##$AXNUC= <1H>\n"
        "##$TILT= no\n##$XDIM= (0..1)\n1024 0\n##END=\n", encoding="latin-1")
    (folder / "title").write_text("ethyl acetate\nin CDCl3\n")
    _, y = spectrum()
    if kind == 0:
        data = np.round(y / 2.0 ** nc_proc).astype(("<" if order == 0 else ">") + "i4")
    else:
        data = y.astype(("<" if order == 0 else ">") + "f8")
    (folder / "1r").write_bytes(data.tobytes())
    return folder / "1r"


def test_int32_and_float64_give_the_same_spectrum_and_the_peaks(tmp_path):
    from engine.domains.science.chemistry import signals

    as_int = instruments.read_trace(experiment(tmp_path / "a", kind=0, order=0, nc_proc=-2))
    as_float = instruments.read_trace(experiment(tmp_path / "b", kind=2, order=1))
    ppm, y = spectrum()
    assert as_int["x"] == pytest.approx(ppm) and as_int["x"][0] == OFFSET
    assert as_int["y"] == pytest.approx(y, abs=0.25) and as_float["y"] == pytest.approx(y)
    assert as_int["x_label"] == "chemical shift (ppm)"
    table = signals.read_xy(tmp_path / "a" / "10" / "pdata" / "1" / "1r")
    found = sorted(p["x"] for p in signals.peak_list(table["x"], table["y"])["peaks"][:2])
    assert found == pytest.approx([1.25, 7.26], abs=0.005)


def test_family_and_description(tmp_path):
    from engine.core.settings import ScienceSettings

    path = experiment(tmp_path)
    assert science_family(path) == "instrument"
    settings = ScienceSettings()
    text, files = describe(path, settings, tmp_path / "outputs")
    assert "Bruker TopSpin processed 1D NMR spectrum" in text and "nucleus: 1H" in text
    assert "solvent: CDCl3" in text and "title: ethyl acetate in CDCl3" in text and "chem_analyze peaks" in text
    assert files and files[0].suffix == ".png"
    assert "chemical shift (ppm)" in short_description(path, settings)


def test_refusals(tmp_path):
    alone = tmp_path / "alone" / "1r"
    alone.parent.mkdir()
    alone.write_bytes(b"\0" * 64)
    assert science_family(alone) is None                         # no procs next to it: not claimed
    wide = experiment(tmp_path / "wide", size=SI // 4)            # 4x more values than SI: a 2D file or a mix-up
    with pytest.raises(ScienceError, match="2D spectrum"):
        instruments.read_trace(wide)
    garbled = experiment(tmp_path / "garbled")
    procs = garbled.parent / "procs"
    procs.write_text(procs.read_text(encoding="latin-1").replace("##$SF= ", "##$XF= "), encoding="latin-1")
    with pytest.raises(ScienceError, match="SF"):
        instruments.read_trace(garbled)

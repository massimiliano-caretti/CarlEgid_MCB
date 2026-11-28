"""
Review round 10, engine/formats/scientific_files: corrupt compressed data and damaged TIFF directories never crash detection (asked
for every inspected file), FITS headers with non-integer or hostile cards are described, the JCAMP DUP expansion and
NPOINTS are bounded, and the peak finder's rolling maximum stays linear-ish on dense spectra.
"""

from __future__ import annotations

import gzip
import struct
import time

import numpy as np
import pytest

from engine.formats.scientific_files import ScienceError
from engine.formats.scientific_files.detect import decompressed_head, science_family
from engine.formats.scientific_files.fits import data_size, read_hdus
from engine.formats.scientific_files.ftir import find_peaks, rolling_max
from engine.formats.scientific_files.slides import tiff_directories
from engine.formats.scientific_files.spectra import asdf_values, read_jcamp
from engine.formats.scientific_files.textio import BoundedReader
from tests.integration.test_sciformats_samples import fits_cards


def _corrupt_gzip(path):
    data = gzip.compress(b">seq1\nACGT\n" * 1000)
    path.write_bytes(data[:10] + b"\xff" * 40 + data[50:])
    return path


def test_corrupt_gzip_head_is_empty_not_an_exception(tmp_path):
    path = _corrupt_gzip(tmp_path / "reads.fa.gz")
    assert decompressed_head(path) == b""
    assert science_family(path) is None


def test_corrupt_gzip_lines_raise_a_science_error(tmp_path):
    path = _corrupt_gzip(tmp_path / "reads.fa.gz")
    with BoundedReader(path) as reader, pytest.raises(ScienceError, match="damaged"):
        list(reader.lines())


def test_damaged_tiff_directory_does_not_raise(tmp_path):
    entry = struct.pack("<HHI", 256, 16, 1) + b"\x00\x00\x00\x00"       # a LONG8 width in a classic TIFF
    path = tmp_path / "scan.tif"
    path.write_bytes(b"II*\x00" + struct.pack("<I", 8) + struct.pack("<H", 1) + entry + struct.pack("<I", 0))
    assert tiff_directories(path) == []
    assert science_family(path) is None


def test_fits_cards_that_are_not_integers_are_described(tmp_path):
    header = fits_cards([("SIMPLE", True), ("BITPIX", 8), ("NAXIS", "two"), ("TFIELDS", "x"), ("OBJECT", "M1")])
    path = tmp_path / "odd.fits"
    path.write_bytes(header)
    hdus, _gz, _note = read_hdus(path)
    assert hdus[0].naxes == [] and hdus[0].data_size == 0


def test_fits_negative_pcount_cannot_move_backwards():
    assert data_size({"BITPIX": 8, "NAXIS": 2, "NAXIS1": 10, "NAXIS2": 10, "PCOUNT": -1000}, False) == 100


def test_jcamp_dup_flood_is_refused():
    line = "1000 " + "A" + "S9999999" * 3
    with pytest.raises(ScienceError, match="DUP"):
        asdf_values(line)


def test_jcamp_hostile_npoints_is_ignored(tmp_path):
    path = tmp_path / "s.jdx"
    path.write_text("##TITLE=x\n##JCAMP-DX=4.24\n##XUNITS=1/CM\n##YUNITS=ABSORBANCE\n##FIRSTX=4000\n##LASTX=3990\n"
                    "##NPOINTS=inf\n##XYDATA=(X++(Y..Y))\n4000 1 2 3 4 5 6 7 8 9 10 11\n##END=\n")
    spectrum = read_jcamp(path)
    assert spectrum.y.size == 11


def test_rolling_max_matches_the_naive_window():
    values = np.random.default_rng(3).normal(size=2000)
    for width in (1, 2, 5, 64, 129):
        expected = np.lib.stride_tricks.sliding_window_view(values, width).max(axis=1)
        assert np.array_equal(rolling_max(values, width), expected)


def test_dense_spectrum_peaks_are_fast():
    x = np.linspace(400, 4000, 2_000_000)                  # 0.0018 cm-1 spacing: a 4 cm-1 window of ~2200 points
    signal = np.exp(-((x - 1715) / 10) ** 2)
    start = time.monotonic()
    peaks = find_peaks(x, signal, 5)
    assert time.monotonic() - start < 20
    assert peaks and abs(x[peaks[0][0]] - 1715) < 1

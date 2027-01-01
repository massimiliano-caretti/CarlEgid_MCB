"""Regression tests of the scientific-file defects found by the review of 2026-10-29."""

from __future__ import annotations

from engine.formats.scientific_files.fits import read_hdus


def _header(cards: list[str]) -> bytes:
    text = "".join(card.ljust(80) for card in cards + ["END"])
    return text.ljust(2880).encode("ascii")


def test_fits_with_a_trailing_byte_is_still_described(tmp_path):
    path = tmp_path / "f2.fits"
    path.write_bytes(_header(["SIMPLE  =                    T", "BITPIX  =                    8",
                              "NAXIS   =                    0"]) + b"\n")
    hdus, _gz, note = read_hdus(path)
    assert len(hdus) == 1 and "trailing bytes" in note

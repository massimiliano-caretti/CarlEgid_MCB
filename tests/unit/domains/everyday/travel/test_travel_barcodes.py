"""
engine/domains/everyday/travel/barcodes.py (L5.3c): ticket codes decoded from real QR pictures with zxing-cpp
(pictures and PDF tickets made here), the zbarimg fallback and pdftoppm rendering with the programs faked, the
limits on pages and pictures, damaged picture streams; the IATA boarding-pass string with several legs, conditional
fields, a leap-year day and its description.
"""

from __future__ import annotations

import subprocess
import types
from datetime import date
from pathlib import Path

import pytest

from engine.domains.everyday.travel import barcodes

zxingcpp = pytest.importorskip("zxingcpp")
Image = pytest.importorskip("PIL.Image")


def _qr(text: str):
    import numpy as np

    pixels = np.array(zxingcpp.write_barcode_to_image(zxingcpp.create_barcode(text, zxingcpp.BarcodeFormat.QRCode),
                                                      scale=6))
    picture = Image.new("L", (pixels.shape[1] + 60, pixels.shape[0] + 60), 255)   # a quiet zone around it
    picture.paste(Image.fromarray(pixels), (30, 30))
    return picture.convert("RGB")


def _pdf(path: Path, *pictures) -> Path:
    first, *rest = pictures
    first.save(path, "PDF", save_all=True, append_images=rest, resolution=72)
    return path


def _blank():
    return Image.new("RGB", (120, 120), "white")


def _programs(monkeypatch, installed=(), zxing=True, run=None):
    monkeypatch.setattr(barcodes, "has_zxing", lambda: zxing)
    monkeypatch.setattr(barcodes, "which", lambda name: f"/usr/bin/{name}" if name in installed else None)
    calls = []

    def fake_run(command, **kwargs):
        calls.append(command)
        out = run(command) if run else ""
        return subprocess.CompletedProcess(command, 0, out, "")

    monkeypatch.setattr(barcodes.processes, "run", fake_run)
    return calls


# --------------------------------------------------------------------------- #
# Pictures
# --------------------------------------------------------------------------- #

def test_a_qr_picture_is_decoded_with_zxing(tmp_path, monkeypatch):
    assert barcodes.has_zxing()                               # installed in CarlEgid's environment (importorskip)
    _programs(monkeypatch)
    _qr("TRENITALIA PNR X7Y8Z9").save(tmp_path / "ticket.png")
    codes, tool = barcodes.decode_image(tmp_path / "ticket.png")
    assert tool == "zxing-cpp" and [(c.text, c.format, c.source) for c in codes] == \
        [("TRENITALIA PNR X7Y8Z9", "QRCode", "ticket.png")]


def test_zbarimg_fallback_reads_its_output(tmp_path, monkeypatch):
    calls = _programs(monkeypatch, {"zbarimg"}, zxing=False,
                      run=lambda command: "QR-Code:HELLO:WORLD\nEAN-13:8001234567890\nnoise without colon\n")
    codes, tool = barcodes.decode_image(tmp_path / "ticket.png")
    assert tool == "zbarimg" and [(c.text, c.format) for c in codes] == [("HELLO:WORLD", "QR-Code"),
                                                                         ("8001234567890", "EAN-13")]
    assert calls == [["/usr/bin/zbarimg", "-q", str(tmp_path / "ticket.png")]]


def test_no_decoder_installed(tmp_path, monkeypatch):
    _programs(monkeypatch, zxing=False)
    assert barcodes.decode_image(tmp_path / "ticket.png") == ([], "")
    assert barcodes.decode_pdf(tmp_path / "ticket.pdf") == ([], "", [])
    assert barcodes._zbar(tmp_path / "ticket.png") == []


# --------------------------------------------------------------------------- #
# PDF tickets
# --------------------------------------------------------------------------- #

def test_pdf_pictures_decoded_and_repeated_codes_kept_once(tmp_path, monkeypatch):
    _programs(monkeypatch)
    pdf = _pdf(tmp_path / "ticket.pdf", _qr("SEAT 12A"), _qr("SEAT 12A"), _qr("SEAT 14C"))
    codes, tool, notes = barcodes.decode_pdf(pdf)
    assert tool == "zxing-cpp" and notes == []
    assert [(c.text, c.source) for c in codes] == [("SEAT 12A", "page 1 image 1"), ("SEAT 14C", "page 3 image 1")]


def test_pdf_pictures_through_zbarimg(tmp_path, monkeypatch):
    saved = []

    def zbar(command):
        saved.append(Path(command[-1]).is_file())
        return "QR-Code:FROM ZBAR\n"

    _programs(monkeypatch, {"zbarimg"}, zxing=False, run=zbar)
    codes, tool, _ = barcodes.decode_pdf(_pdf(tmp_path / "ticket.pdf", _qr("ignored")))
    assert tool == "zbarimg" and [(c.text, c.source) for c in codes] == [("FROM ZBAR", "page 1 image 1")]
    assert saved == [True]                                    # the picture was written for zbarimg to read


def test_vector_codes_need_pdftoppm(tmp_path, monkeypatch):
    _programs(monkeypatch)
    codes, _, notes = barcodes.decode_pdf(_pdf(tmp_path / "ticket.pdf", _blank()))
    assert codes == [] and "pdftoppm (Poppler) is not installed" in notes[0]


def test_vector_codes_found_on_rendered_pages(tmp_path, monkeypatch):
    def render(command):
        prefix = Path(command[-1])
        _qr("RENDERED CODE").save(prefix.parent / f"{prefix.name}-02.png")
        return ""

    calls = _programs(monkeypatch, {"pdftoppm"}, run=render)
    codes, _, notes = barcodes.decode_pdf(_pdf(tmp_path / "ticket.pdf", _blank(), _blank()))
    assert [(c.text, c.source) for c in codes] == [("RENDERED CODE", "page 2 (rendered)")]
    assert notes == ["pages rendered with pdftoppm to find the codes"]
    assert calls[0][:8] == ["/usr/bin/pdftoppm", "-r", "200", "-png", "-f", "1", "-l", "2"]


def test_page_and_picture_limits(tmp_path, monkeypatch):
    _programs(monkeypatch)
    monkeypatch.setattr(barcodes, "MAX_PDF_PAGES", 2)
    monkeypatch.setattr(barcodes, "MAX_IMAGES", 1)
    pdf = _pdf(tmp_path / "ticket.pdf", _qr("FIRST"), _qr("SECOND"), _qr("THIRD"))
    codes, _, notes = barcodes.decode_pdf(pdf)
    assert [c.text for c in codes] == ["FIRST"] and notes == ["only the first 2 pages were read"]


def test_damaged_pictures_are_skipped(tmp_path, monkeypatch):
    _programs(monkeypatch)

    class Broken:
        @property
        def image(self):
            raise OSError("bad stream")

    class Page:
        def __init__(self, images):
            self._images = images

        @property
        def images(self):
            if self._images is None:
                raise ValueError("unsupported filter")
            return self._images

    good = types.SimpleNamespace(image=_qr("GOOD"))
    reader = types.SimpleNamespace(pages=[Page(None), Page([Broken(), good])])
    monkeypatch.setattr("pypdf.PdfReader", lambda path: reader)
    codes, _, notes = barcodes.decode_pdf(tmp_path / "ticket.pdf")
    assert [(c.text, c.source) for c in codes] == [("GOOD", "page 2 image 2")] and notes == []


# --------------------------------------------------------------------------- #
# IATA boarding passes
# --------------------------------------------------------------------------- #

def _leg(pnr, origin, to, carrier, flight, day, cabin, seat, sequence, conditional=""):
    size = format(len(conditional), "02X")
    return (pnr.ljust(7) + origin + to + carrier.ljust(3) + flight.ljust(5) + day + cabin + seat + sequence.ljust(5)
            + "1" + size + conditional)


def _pass(*legs, name="ROSSI/MARIO", ticket="E"):
    return f"M{len(legs)}" + name.ljust(20) + ticket + "".join(legs)


def test_two_legs_with_conditional_fields():
    text = _pass(_leg("XYZ789", "PSA", "FCO", "AZ", "0110", "060", "Y", "012C", "0042", conditional="ABCDEF"),
                 _leg("XYZ789", "FCO", "JFK", "AZ", "0608", "060", "W", "033K", "0007"))
    info = barcodes.parse_bcbp(text, reference=date(2028, 3, 10))
    first, second = info["legs"]
    assert first["date"] == "2028-02-29" and first["cabin"] == "economy"          # 2028 is a leap year
    assert (second["from"], second["to"], second["flight"], second["cabin"], second["seat"]) == \
        ("FCO", "JFK", "608", "premium economy", "33K")
    described = barcodes.describe_bcbp(info)
    assert described.startswith("Boarding pass (IATA BCBP) of MARIO ROSSI — electronic ticket")
    assert "AZ110 PSA → FCO on 2028-02-29 (day 60 of the year" in described and "seat 33K" in described


def test_day_366_only_in_a_leap_year_and_unknown_cabin():
    text = _pass(_leg("ABC", "LIN", "CDG", "AF", "1", "366", "Z", "    ", "", conditional=""), ticket=" ")
    info = barcodes.parse_bcbp(text, reference=date(2025, 6, 1))
    leg = info["legs"][0]
    assert leg["date"] == "2024-12-31" and leg["cabin"] == "" and not info["electronic_ticket"]
    assert "cabin Z" in barcodes.describe_bcbp(info) and "check-in sequence -" in barcodes.describe_bcbp(info)


def test_blank_day_and_bad_conditional_size():
    leg = _leg("ABC", "LIN", "CDG", "AF", "0001", "   ", "J", "001A", "0001")
    text = _pass(leg[:-2] + "ZZ")
    info = barcodes.parse_bcbp(text)
    assert info["legs"][0]["date"] == "" and info["legs"][0]["day_of_year"] is None
    assert "on ?" in barcodes.describe_bcbp(info)


def test_strings_that_are_not_boarding_passes():
    assert not barcodes.looks_like_bcbp("X" * 70)
    with pytest.raises(ValueError, match="no complete leg"):
        barcodes.parse_bcbp("M0" + "A/B".ljust(20) + "E" + "x" * 40)          # zero legs declared
    two_declared = barcodes.parse_bcbp("M2" + "A/B".ljust(20) + "E" + "x" * 40)  # the second leg is cut short
    assert len(two_declared["legs"]) == 1

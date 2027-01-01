"""
The cleaned PDF keeps nothing of what was redacted outside the page text (review 2026-10-29): an image dropped from
an area leaves the file, a form field inside an area loses its value and appearance, the terms leave the outline,
the marked-content /ActualText and the annotations, the verification searches every decoded string and stream, and
white text on a BLACK background is not taken for hidden text.
"""

from __future__ import annotations

import re
import zlib
from pathlib import Path

from engine.formats.legal_documents.pdf_redaction.clean import clean_pdf
from engine.formats.legal_documents.pdf_redaction.report import open_reader
from engine.formats.legal_documents.pdf_redaction.scrub import residues


def raw_pdf(path: Path, content: bytes, extra=(), resources=b"<< /Font << /F1 5 0 R >> >>", root_extra=b"",
            page_extra=b"") -> Path:
    objects = [b"<< /Type /Catalog /Pages 2 0 R " + root_extra + b">>",
               b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R " + page_extra +
               b"/Resources " + resources + b" >>",
               b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream",
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>", *extra]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    start = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, start)
    path.write_bytes(bytes(out))
    return path


def everything(path: Path) -> bytes:
    data = path.read_bytes()
    chunks = [data]
    for match in re.finditer(rb"stream\r?\n(.*?)endstream", data, re.S):
        try:
            chunks.append(zlib.decompress(match.group(1)))
        except zlib.error:
            pass
    return b"\n".join(chunks)


def test_image_inside_an_area_leaves_the_file(tmp_path):
    image = (b"<< /Type /XObject /Subtype /Image /Width 2 /Height 1 /ColorSpace /DeviceGray /BitsPerComponent 8 "
             b"/Length 2 >>\nstream\nXY\nendstream")
    source = raw_pdf(tmp_path / "in.pdf", b"q 100 0 0 20 100 700 cm /Im1 Do Q\n", [image],
                     b"<< /Font << /F1 5 0 R >> /XObject << /Im1 6 0 R >> >>")
    outcome = clean_pdf(source, tmp_path / "out.pdf", boxes=[{"page": 1, "rect": [90, 690, 210, 730]}])
    assert outcome.images_removed == 1 and outcome.verified
    assert b"/Image" not in everything(tmp_path / "out.pdf")
    assert "removed images still in the file: 0" in outcome.checks


def test_form_field_inside_an_area_loses_value_and_appearance(tmp_path):
    widget = (b"<< /FT /Tx /T (ssn) /V (SECRETSSN) /Subtype /Widget /Type /Annot /Rect [90 690 210 730] /P 3 0 R "
              b"/AP << /N 8 0 R >> >>")
    appearance = b"<< /Type /XObject /Subtype /Form /BBox [0 0 120 40] /Length 20 >>\nstream\n(SECRETSSN) Tj      \nendstream"
    source = raw_pdf(tmp_path / "in.pdf", b"BT /F1 12 Tf 300 300 Td (hello) Tj ET", [b"<< /Fields [7 0 R] >>", widget,
                     appearance], root_extra=b"/AcroForm 6 0 R ", page_extra=b"/Annots [7 0 R] ")
    outcome = clean_pdf(source, tmp_path / "out.pdf", boxes=[{"page": 1, "rect": [80, 680, 220, 740]}])
    assert b"SECRETSSN" not in everything(tmp_path / "out.pdf")
    assert outcome.verified


def test_terms_leave_outlines_actual_text_and_annotations(tmp_path):
    extra = [b"<< /Type /Outlines /First 7 0 R /Last 7 0 R /Count 1 >>",
             b"<< /Title (Payment to SECRETNAME) /Parent 6 0 R /Dest [3 0 R /Fit] >>",
             b"<< /Type /Annot /Subtype /Text /Rect [10 10 20 20] /Contents (call SECRETNAME) >>"]
    content = b"/Span << /ActualText (SECRETNAME) >> BDC BT /F1 12 Tf 100 700 Td (Paid SECRETNAME today) Tj ET EMC"
    source = raw_pdf(tmp_path / "in.pdf", content, extra, root_extra=b"/Outlines 6 0 R ",
                     page_extra=b"/Annots [8 0 R] ")
    assert residues(open_reader(source.open("rb")), ["secretname"], set())[0] == ["secretname"]
    outcome = clean_pdf(source, tmp_path / "out.pdf", terms=["SecretName"])
    assert b"SECRETNAME" not in everything(tmp_path / "out.pdf")
    assert outcome.verified and "terms still extractable: none" in outcome.checks
    reader = open_reader((tmp_path / "out.pdf").open("rb"))
    assert reader.outline[0].title == "Payment to ***"


def test_verification_finds_a_term_in_any_string(tmp_path):
    extra = [b"<< /Type /Annot /Subtype /Text /Rect [10 10 20 20] /Contents (call SECRETNAME) >>"]
    source = raw_pdf(tmp_path / "in.pdf", b"BT /F1 12 Tf 100 700 Td (nothing) Tj ET", extra,
                     page_extra=b"/Annots [6 0 R] ")
    found, images = residues(open_reader(source.open("rb")), ["SECRETNAME", "absent"], set())
    assert found == ["SECRETNAME"] and images == 0


def test_white_text_on_black_is_not_hidden_text(tmp_path):
    content = b"0 0 0 rg 90 690 200 30 re f 1 1 1 rg BT /F1 12 Tf 100 700 Td (VISIBLE) Tj ET"
    source = raw_pdf(tmp_path / "in.pdf", content)
    outcome = clean_pdf(source, tmp_path / "out.pdf", cover_detected=False, remove_white_text=True)
    assert outcome.removed_glyphs == 0
    assert "VISIBLE" in open_reader((tmp_path / "out.pdf").open("rb")).pages[0].extract_text()

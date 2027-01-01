"""The PDF toolkit's pure core (engine/formats/pdf_ops): pages, bookmarks, stamps, encryption and forms (RG-2)."""

from __future__ import annotations

import io
import time

import pytest
from pypdf import PdfReader

from engine.formats.pdf_ops import PdfOpsError, is_encrypted, open_pdf, page_count, page_ranges
from engine.formats.pdf_ops.forms import fields, fill, flatten
from engine.formats.pdf_ops.pages import merge, outline_size, rotate, split
from engine.formats.pdf_ops.stamp import decrypt, encrypt, watermark
from tests.support.samples.pdf_samples import fillable_form, outline_titles, text_pages, with_outline


def _reader(data: bytes) -> PdfReader:
    return PdfReader(io.BytesIO(data))


# --------------------------------------------------------------------------- #
# Page ranges
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("text,expected", [("1-3, 5, 8-", [0, 1, 2, 4, 7, 8, 9]), ("", list(range(10))),
                                           ("all", list(range(10))), ("last", [9]), ("3..4", [2, 3]),
                                           ("2,2,1", [1, 0])])
def test_page_ranges(text, expected):
    assert page_ranges(text, 10) == expected


@pytest.mark.parametrize("text", ["0", "11", "5-3", "a-b"])
def test_page_ranges_refuse_pages_that_are_not_there(text):
    with pytest.raises(PdfOpsError):
        page_ranges(text, 10)


# --------------------------------------------------------------------------- #
# Merge, split, rotate: the bookmarks follow their pages
# --------------------------------------------------------------------------- #

def test_merge_keeps_every_bookmark_on_its_new_page():
    data, pages, bookmarks = merge([("a.pdf", with_outline(3, "A")), ("b.pdf", with_outline(2, "B"))])
    titles = outline_titles(data)
    assert pages == 5 and page_count(data) == 5 and bookmarks == outline_size(data) == 7
    assert ("A start", 0, 0) in titles and ("A p3", 1, 2) in titles
    assert ("B start", 0, 3) in titles and ("B p2", 1, 4) in titles


def test_merge_with_one_bookmark_per_file():
    data, _, _ = merge([("first.pdf", with_outline(2, "A")), ("second.pdf", text_pages([["plain"]]))], True)
    titles = outline_titles(data)
    assert titles[0] == ("first.pdf", 0, 0) and ("A p2", 2, 1) in titles and ("second.pdf", 0, 2) in titles


def test_merge_needs_two_files_and_refuses_an_encrypted_one():
    with pytest.raises(PdfOpsError, match="at least two"):
        merge([("a.pdf", text_pages([["x"]]))])
    locked = encrypt(text_pages([["secret"]]), "pw")
    with pytest.raises(PdfOpsError, match="decrypt it first"):
        merge([("a.pdf", text_pages([["x"]])), ("locked.pdf", locked)])


def test_merge_of_100_pages_is_under_a_second():
    first, second = with_outline(50, "A"), with_outline(50, "B")
    started = time.perf_counter()
    data, pages, bookmarks = merge([("a.pdf", first), ("b.pdf", second)])
    elapsed = time.perf_counter() - started
    assert pages == 100 and bookmarks == 102 and outline_titles(data)[-1] == ("B p50", 1, 99)
    assert elapsed < 1.0, f"100-page merge took {elapsed:.3f} s"


def test_split_by_ranges_keeps_the_bookmarks_of_the_kept_pages():
    parts = split(with_outline(10, "A"), ["2-3", "9-"])
    assert [(part.label, part.pages) for part in parts] == [("2-3", 2), ("9-10", 2)]
    # the parent bookmark (page 1, not kept) now points at its first kept child
    assert outline_titles(parts[0].data) == [("A start", 0, 0), ("A p2", 1, 0), ("A p3", 1, 1)]
    assert outline_titles(parts[1].data) == [("A start", 0, 0), ("A p9", 1, 0), ("A p10", 1, 1)]
    assert _reader(parts[1].data).pages[0].extract_text().strip() == "A page 9"


def test_split_every_n_pages():
    parts = split(text_pages([[f"page {n}"] for n in range(1, 8)]), every=3)
    assert [(part.label, part.pages) for part in parts] == [("1-3", 3), ("4-6", 3), ("7", 1)]
    with pytest.raises(PdfOpsError, match="ranges"):
        split(text_pages([["x"]]))


def test_rotate_chosen_pages_only():
    data, count = rotate(text_pages([["a"], ["b"], ["c"]]), 90, "2-")
    assert count == 2 and [page.rotation for page in _reader(data).pages] == [0, 90, 90]
    data, _ = rotate(data, -90, "2")
    assert [page.rotation for page in _reader(data).pages] == [0, 0, 90]
    with pytest.raises(PdfOpsError):
        rotate(data, 45)


# --------------------------------------------------------------------------- #
# Watermarks, encryption
# --------------------------------------------------------------------------- #

def test_text_watermark_on_the_chosen_pages():
    data, count = watermark(text_pages([["one"], ["two"]]), text="CONFIDENTIAL", pages="2", opacity=0.3)
    reader = _reader(data)
    assert count == 1 and "CONFIDENTIAL" not in reader.pages[0].extract_text()
    assert "CONFIDENTIAL" in reader.pages[1].extract_text() and "two" in reader.pages[1].extract_text()


def test_pdf_stamp_under_the_content():
    data, count = watermark(text_pages([["body text"]]), stamp=text_pages([["DRAFT STAMP"]]), under=True)
    text = _reader(data).pages[0].extract_text()
    assert count == 1 and "DRAFT STAMP" in text and "body text" in text
    assert text.index("DRAFT STAMP") < text.index("body text")          # drawn first: under


def test_watermark_refusals_say_what_to_do():
    with pytest.raises(PdfOpsError, match="text or"):
        watermark(text_pages([["x"]]))
    with pytest.raises(PdfOpsError, match="give a PDF page as the stamp"):
        watermark(text_pages([["x"]]), text="水印")


def test_encrypt_then_decrypt_round_trip():
    locked = encrypt(text_pages([["secret page"]]), "open-me", allow=["print"])
    assert is_encrypted(locked)
    with pytest.raises(PdfOpsError, match="decrypt it first"):
        open_pdf(locked)
    with pytest.raises(PdfOpsError, match="wrong password"):
        open_pdf(locked, password="nope")
    assert "secret page" in open_pdf(locked, password="open-me").pages[0].extract_text()
    opened = decrypt(locked, "open-me")
    assert not is_encrypted(opened) and "secret page" in _reader(opened).pages[0].extract_text()
    with pytest.raises(PdfOpsError, match="not encrypted"):
        decrypt(opened, "open-me")


# --------------------------------------------------------------------------- #
# Forms
# --------------------------------------------------------------------------- #

def test_fields_lists_kinds_options_and_flags():
    found, xfa = fields(fillable_form())
    by_name = {entry["name"]: entry for entry in found}
    assert not xfa and set(by_name) == {"name", "agree", "country", "code", "size"}
    assert by_name["agree"]["type"] == "checkbox" and by_name["agree"]["options"] == ["Yes"]
    assert by_name["country"]["options"] == ["Italy", "France"] and by_name["size"]["options"] == ["S", "M"]
    assert by_name["code"]["read_only"] and by_name["code"]["value"] == "X1"


def test_fill_reads_the_values_back():
    report = fill(fillable_form(), {"name": "Sample Applicant", "agree": True, "country": "France", "size": "M"})
    assert report.verified and report.filled == ["name", "agree", "country", "size"] and not report.problems
    values = {name: field.get("/V") for name, field in _reader(report.data).get_fields().items()}
    assert values == {"name": "Sample Applicant", "agree": "/Yes", "country": "France", "size": "/M", "code": "X1"}


def test_fill_and_flatten_leaves_the_values_as_page_content():
    report = fill(fillable_form(), {"name": "Sample Applicant", "agree": "yes", "country": "France", "size": "/M"},
                  flatten=True)
    reader = _reader(report.data)
    assert report.verified and reader.get_fields() is None and "/AcroForm" not in reader.trailer["/Root"]
    text = reader.pages[0].extract_text()
    assert "Sample Applicant" in text and "France" in text and "X1" in text   # the field not given keeps its value
    assert not any(annotation.get_object().get("/Subtype") == "/Widget"
                   for annotation in reader.pages[0].get("/Annots", []) or [])


def test_flattened_radio_shows_the_chosen_kid_only():
    page = _reader(fill(fillable_form(), {"size": "M"}, flatten=True).data).pages[0]
    content = page.get_contents().get_data().decode()
    xobjects = page["/Resources"]["/XObject"]

    def drawn_at(x: str) -> bytes:
        line = next(line for line in content.splitlines() if f" {x} 530.0000 cm" in line)
        return xobjects[line.split()[-3]].get_object().get_data()

    assert drawn_at("120.0000").strip() == b"" and drawn_at("150.0000").strip() != b""    # S off, M on


def test_fill_reports_what_it_did_not_apply():
    report = fill(fillable_form(), {"nmae": "x", "code": "Z", "country": "Spain", "agree": "maybe", "name": "Ok"})
    problems = " | ".join(report.problems)
    assert report.filled == ["name"] and report.verified
    assert "did you mean name" in problems and "read-only" in problems and "Italy, France" in problems
    assert "true or false" in problems


def test_fill_without_fields_and_flatten_of_the_current_values():
    with pytest.raises(PdfOpsError, match="no fillable fields"):
        fill(text_pages([["no form"]]), {"a": "b"})
    filled = fill(fillable_form(), {"name": "Second Sample"}).data
    report = flatten(filled)
    assert report.verified and "Second Sample" in _reader(report.data).pages[0].extract_text()
    with pytest.raises(PdfOpsError, match="nothing to flatten"):
        flatten(report.data)

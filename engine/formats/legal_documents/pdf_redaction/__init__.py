"""
PDF redaction and metadata check, and the cleaned copy.

check_pdf(path) reads the file (never writes it) and reports:
  covered text      text drawn under a filled dark rectangle (drawn before it, or dark text on it: "black on black"),
                    under a dark or redaction-looking annotation (Square / Polygon / Ink / Highlight / FreeText with a
                    dark colour, Stamp), and the text an unapplied Redact annotation only marks - all still extractable;
  hidden content    optional-content layers OFF by default and the text in them, white text not on a dark background,
                    invisible text (render mode 3: normal for the OCR layer of a scan), text outside the page, tiny text;
  metadata          the Info dictionary, the XMP packet (creator tool, producer, the xmpMM:History events), page-level
                    XMP and PieceInfo (application private data);
  history           incremental updates (each %%EOF after the first, linearization accounted), and for each earlier
                    revision the words it shows that the final one no longer does (removed but still in the file);
  attachments       embedded files (the EmbeddedFiles name tree, FileAttachment annotations), with names and sizes;
  actions           document / page / annotation / field JavaScript, Launch and SubmitForm actions; form fields with
                    values; encryption.

clean_pdf(path, output, ...) writes a NEW file (the original is never touched; the result is a full rewrite, so the
incremental history is gone too):
  true redaction    the glyphs under the redaction areas are removed from the content streams (replaced by
                    displacements, the rest of the text keeps its place) and a black box is drawn over each area; the
                    areas are the unapplied Redact annotations, the dark boxes that cover text, the boxes given (page +
                    rectangle in PDF points), the occurrences of the terms given; images that lie mostly inside an area
                    are removed (an image only partly inside is reported: its pixels are not edited);
  hidden content    text in hidden layers, off the page and tiny is removed (white text only when asked);
  stripped          Info, XMP (document and pages), PieceInfo, embedded files, FileAttachment annotations, JavaScript
                    and Launch / SubmitForm actions; the Redact annotations applied and the annotations in the areas;
  verified          the copy is reopened: no glyph left in the areas, the terms no longer extracted, no metadata, no
                    attachments, no JavaScript.
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: report, pages, document, clean, scrub. Every name of the old module stays importable from
# here: its imports, then its definitions (re-exports).
import io
import re
from dataclasses import dataclass, field
from pathlib import Path

from engine.formats.legal_documents.pdf_content import (
    PageScan,
    area,
    bounds,
    center_inside,
    intersection,
    is_dark,
    is_white,
    luminance,
    rewrite_unit,
    scan_document,
)

from engine.formats.legal_documents.pdf_redaction.report import (
    CLEAN_SUFFIX,
    COVER_MIN_AREA,
    DARK_ANNOTATIONS,
    Finding,
    MAX_LISTED,
    MAX_REVISIONS_COMPARED,
    PdfCheckError,
    PdfReport,
    SNIPPET,
    TINY_FONT,
    _box_text,
    _resolve,
    _snip,
    open_reader,
)
from engine.formats.legal_documents.pdf_redaction.pages import (
    _annotation_boxes,
    _annotation_color,
    _annotations,
    _dark_background,
    _glyphs_in,
    _text_of,
    check_pages,
)
from engine.formats.legal_documents.pdf_redaction.document import (
    XMP_FIELDS,
    _action_kinds,
    _file_spec_line,
    _name_tree,
    _note_action,
    _script_snippet,
    _words,
    check_document,
    check_history,
    check_pdf,
    read_xmp,
)
from engine.formats.legal_documents.pdf_redaction.clean import (
    CleanOutcome,
    _draw_boxes,
    _matches_in_page,
    _strip_document,
    verify_clean,
)


# Names that tests patch: they live in ONE module (the one that defines them) and are always read from it, so a
# patch of that module is seen by every reader, here included (`from <this package> import name` reads it at call
# time through __getattr__).
_PATCHED = {
    "clean_pdf": "clean",
}


def __getattr__(name):
    if name in _PATCHED:
        import importlib
        return getattr(importlib.import_module(f"{__name__}.{_PATCHED[name]}"), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()) | set(_PATCHED))

"""
Word tracked changes and comments.

Reading (DocxReport.read):
  revisions   w:ins / w:del / w:moveFrom / w:moveTo (runs, paragraph marks, table rows), w:rPrChange (formatting, with
              what changed: "bold added", "size changed"...), w:pPrChange and the table / section / numbering changes,
              each with author, date, the text and the paragraph; in the body, footnotes, endnotes, headers, footers
              and comments.
  comments    comments.xml with commentsExtended.xml: author, date, text, the anchored text (commentRangeStart ..
              commentRangeEnd), replies (w15:paraIdParent) and the resolved flag (w15:done).
  views       the document with the revisions marked ([-deleted-](R2) {+inserted+}(R3), [hidden: ...] for hidden
              text), the accept-all and the
              reject-all text. A deleted paragraph mark joins the paragraph with the next one when accepted, an
              inserted one when rejected; a deleted / inserted table row disappears the same way.
  also        "track changes" on in settings.xml, hidden text (w:vanish), the core / app properties (author, last
              modified by, revision number, application, editing time).

Writing:
  apply_edits(path, edits, author, output)   a COPY with tracked changes from a list of edits (replace, delete, insert
              before / after an anchor text, a comment on the edited range); the copy is reopened and checked: it opens
              in python-docx, every revision made is there, rejecting only those revisions gives back the original
              text and accepting them gives the expected one.
  redline(a, b) / write_redline_docx         a word-level comparison of two versions (.docx or text): paragraphs
              aligned first, then words; written as a .docx whose tracked changes turn A into B (verified the same way:
              accept-all == B, reject-all == A).

Every part is read through engine/knowledge/format_safety (archive limits, entity declarations refused).
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: package, revisions, edits, redline, report. Every name of the old module stays
# importable from here: its imports, then its definitions (re-exports).
import copy
import difflib
import re
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from engine.formats.common.safety import MAX_XML_BYTES, SafeZip, check_xml

from engine.formats.legal_documents.docx_revisions.package import (
    CHANGE_KINDS,
    COMMENTS_CT,
    COMMENTS_REL,
    CT_NS,
    DELETED_TAGS,
    DocxError,
    DocxPackage,
    FORMAT_NAMES,
    INSERTED_TAGS,
    IdSource,
    MAX_LISTED,
    OFFICE_DOCUMENT_REL,
    OFF_VALUES,
    REL_NS,
    REVISION_TAGS,
    RUN_KINDS,
    RUN_TEXT,
    SNIPPET,
    W14_NS,
    W15_NS,
    W_DEL,
    W_DELTEXT,
    W_INS,
    W_MOVEFROM,
    W_MOVETO,
    W_NS,
    W_P,
    W_PPR,
    W_R,
    W_RPR,
    W_T,
    W_TR,
    W_TRPR,
    XML_NS,
    _ensure_comments_part,
    now_stamp,
    parse_xml,
    serialize,
    w,
    write_package,
)
from engine.formats.legal_documents.docx_revisions.revisions import (
    Comment,
    Decide,
    Revision,
    Segment,
    _is_on,
    _kept,
    _properties,
    accept_all,
    element_text,
    format_difference,
    mark_revision,
    marked_paragraph,
    owner_paragraph,
    reject_all,
    row_revision,
    segments,
    top_paragraphs,
    view_paragraphs,
)
from engine.formats.legal_documents.docx_revisions.edits import (
    EditOutcome,
    _ancestors_until,
    _matches,
    _normalize_runs,
    _revision_element,
    _runs_between,
    _single_text_run,
    _split_at,
    _text_runs,
    _top_container,
    _visible_pieces,
    _wrap_deleted,
    apply_edits,
    verify_edits,
)
from engine.formats.legal_documents.docx_revisions.redline import (
    Redline,
    RedlineParagraph,
    TOKEN,
    _clean,
    _words,
    redline,
    verify_redline,
    version_paragraphs,
    word_diff,
    write_redline_docx,
)
from engine.formats.legal_documents.docx_revisions.report import (
    DocxReport,
    _bounded_text,
    _snip,
)

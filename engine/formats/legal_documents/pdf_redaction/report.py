"""The PDF check's report (findings) and the reader of a PDF."""

from __future__ import annotations

import re
from dataclasses import dataclass, field



COVER_MIN_AREA = 4.0               # pt^2: a fill smaller than this is a rule or a bullet, not a box
TINY_FONT = 1.0                    # pt on the page
MAX_REVISIONS_COMPARED = 10
MAX_LISTED = 25
SNIPPET = 120
DARK_ANNOTATIONS = ("/Square", "/Polygon", "/Ink", "/Highlight", "/FreeText", "/Circle")
CLEAN_SUFFIX = "_cleaned"


class PdfCheckError(ValueError):
    """The PDF cannot be read (encrypted with a password, damaged)."""


def _snip(text: str, limit: int = SNIPPET) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _box_text(box) -> str:
    return "[" + ", ".join(f"{v:.0f}" for v in box) + "]"


@dataclass
class Finding:
    page: int
    kind: str
    text: str
    box: tuple | None = None
    detail: str = ""

    def line(self) -> str:
        where = f"page {self.page}" + (f" {_box_text(self.box)}" if self.box else "")
        detail = f" ({self.detail})" if self.detail else ""
        return f"{where}: {self.kind}{detail}" + (f": {_snip(self.text)!r}" if self.text else "")


@dataclass
class PdfReport:
    name: str
    pages: int = 0
    covered: list[Finding] = field(default_factory=list)       # text still present under boxes / annotations
    redact_annotations: list[Finding] = field(default_factory=list)
    hidden: list[Finding] = field(default_factory=list)
    metadata: dict[str, str] = field(default_factory=dict)
    xmp: dict[str, str] = field(default_factory=dict)
    xmp_history: list[str] = field(default_factory=list)
    page_metadata: int = 0
    piece_info: int = 0
    revisions: int = 1
    revision_notes: list[str] = field(default_factory=list)
    attachments: list[str] = field(default_factory=list)
    javascript: list[str] = field(default_factory=list)
    actions: list[str] = field(default_factory=list)
    form_fields: list[str] = field(default_factory=list)
    hidden_layers: list[str] = field(default_factory=list)
    image_notes: list[str] = field(default_factory=list)
    encrypted: bool = False
    signed: bool = False
    truncated: bool = False
    # areas the cleaner redacts by default: (page, box, origin)
    areas: list[tuple[int, tuple, str]] = field(default_factory=list)

    def risk_count(self) -> int:
        return (len(self.covered) + len(self.redact_annotations) + len(self.hidden) + len(self.attachments)
                + len(self.javascript) + (1 if self.metadata or self.xmp else 0) + (self.revisions - 1))

    def describe(self) -> str:
        lines = [f"PDF {self.name}: {self.pages} pages" + (", encrypted" if self.encrypted else "")
                 + (", digitally signed (incremental updates after signing are expected)" if self.signed else "")]

        def section(title: str, items: list[str]) -> None:
            if not items:
                return
            lines.append("")
            lines.append(f"{title} ({len(items)}):")
            lines.extend("  " + item for item in items[:MAX_LISTED])
            if len(items) > MAX_LISTED:
                lines.append(f"  ... {len(items) - MAX_LISTED} more")

        section("TEXT STILL PRESENT UNDER BLACK BOXES / COVERING ANNOTATIONS (bad redaction: extractable)",
                [f.line() for f in self.covered])
        section("UNAPPLIED REDACT ANNOTATIONS (the text under them is still in the file)",
                [f.line() for f in self.redact_annotations])
        section("Hidden text and layers", [f.line() for f in self.hidden] + self.hidden_layers)
        section("Images", self.image_notes)
        meta = [f"{k}: {v}" for k, v in self.metadata.items()] + [f"XMP {k}: {v}" for k, v in self.xmp.items()]
        meta += [f"XMP history: {event}" for event in self.xmp_history]
        if self.page_metadata:
            meta.append(f"XMP metadata on {self.page_metadata} pages / objects")
        if self.piece_info:
            meta.append(f"PieceInfo (application private data) on {self.piece_info} pages")
        section("Metadata", meta)
        history = [f"{self.revisions} revisions (incremental updates: earlier versions are still inside the file)"] \
            if self.revisions > 1 else []
        section("Incremental-update history", history + self.revision_notes)
        section("Embedded files", self.attachments)
        section("JavaScript", self.javascript)
        section("Other actions", self.actions)
        section("Form fields with values", self.form_fields)
        if self.truncated:
            lines.append("(Some content streams were too large or damaged and were only partly checked.)")
        if self.risk_count() == 0:
            lines.append("No covered text, hidden content, metadata, history, attachments or JavaScript found.")
        return "\n".join(lines)


# --------------------------------------------------------------------------- #
# Reading
# --------------------------------------------------------------------------- #

def open_reader(source):
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(source, strict=False)
    except (PdfReadError, OSError, ValueError) as exc:
        raise PdfCheckError(f"not a readable PDF: {exc}") from exc
    if reader.is_encrypted:
        try:
            if not reader.decrypt(""):
                raise PdfCheckError("the PDF is encrypted with a password (open it with the password first)")
        except PdfCheckError:
            raise
        except Exception as exc:                     # noqa: BLE001 - unsupported encryption
            raise PdfCheckError(f"the PDF is encrypted and cannot be opened: {exc}") from exc
    return reader


def _resolve(value):
    return value.get_object() if hasattr(value, "get_object") else value

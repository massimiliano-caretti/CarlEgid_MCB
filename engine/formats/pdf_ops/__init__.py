"""
The PDF toolkit (RG-2) on pypdf: bytes in, bytes out, no file system (the pdf_ops tool reads the inputs and writes
every result through CarlEgid's write path: restore point, undo, atomic replace).

  pages.py      merge (outlines kept, one optional bookmark per file), split by page ranges (each part keeps the
                bookmarks of its pages; a parent outside the part points at its first child inside), rotate
  stamp.py      watermark (a text drawn here in Helvetica, or the first page of another PDF; over or under the
                content, with an opacity), encrypt (AES-256, permissions) / decrypt
  forms.py      the AcroForm fields (read-only listing), fill (text, check boxes, radio groups, choices: an unknown
                name or value is reported, never guessed), flatten (the values become page content)
  ocr_layer.py  a searchable text layer on scanned pages: each page without text rendered (pdftoppm) and read by
                Tesseract into an invisible-text PDF page, laid over the original page (the picture unchanged);
                both programs run in the document sandbox (engine/formats/common/programs.run_program)

Shared here: PdfOpsError (what went wrong and what to do), the page-range syntax and the reader / writer helpers.
Encrypted inputs are refused by every operation but decrypt, so a protection is never dropped silently.
"""

from __future__ import annotations

import io
import re

MAX_INPUT_BYTES = 512 * 1024 * 1024     # one input PDF
MAX_PAGES = 10_000                       # pages of one input or one result
_RANGE = re.compile(r"^\s*(\d*)\s*(?:(-|–|\.\.)\s*(\d*))?\s*$")


class PdfOpsError(ValueError):
    """An operation that cannot be done: the text says why and, where it can, what to do instead."""


# --------------------------------------------------------------------------- #
# Page ranges ("1-3, 5, 8-", 1-based, "last" = the last page)
# --------------------------------------------------------------------------- #

def page_ranges(text, count: int) -> list[int]:
    """0-based page indices of a range text ("" / "all" = every page), in the order written, each page once."""
    raw = ",".join(str(part) for part in text) if isinstance(text, (list, tuple)) else str(text or "")
    raw = raw.strip().lower().replace("last", str(count)).replace("end", str(count))
    if raw in ("", "all", "*"):
        return list(range(count))
    found: list[int] = []
    for part in raw.split(","):
        if not part.strip():
            continue
        match = _RANGE.match(part)
        if not match or not (match.group(1) or match.group(3)):
            raise PdfOpsError(f"page range {part.strip()!r}: write pages as 1-3, 5, 8- (from 1; 'last' is page {count})")
        first = int(match.group(1)) if match.group(1) else 1
        last = (int(match.group(3)) if match.group(3) else count) if match.group(2) else first
        if not 1 <= first <= count or not 1 <= last <= count or first > last:
            raise PdfOpsError(f"page range {part.strip()!r}: the document has pages 1-{count}")
        found += [index for index in range(first - 1, last) if index not in found]
    if not found:
        raise PdfOpsError("no page selected")
    return found


# --------------------------------------------------------------------------- #
# Reading and writing
# --------------------------------------------------------------------------- #

def open_pdf(data: bytes, name: str = "the PDF", password: str | None = None):
    """A PdfReader of the bytes; an encrypted file only with its password (decrypt), refused otherwise."""
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    if len(data) > MAX_INPUT_BYTES:
        raise PdfOpsError(f"{name}: {len(data):,} bytes, larger than {MAX_INPUT_BYTES // (1024 * 1024)} MB")
    if not data.lstrip()[:1024].startswith(b"%PDF") and b"%PDF" not in data[:1024]:
        raise PdfOpsError(f"{name} is not a PDF")
    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted:
            if password is None:
                raise PdfOpsError(f"{name} is encrypted: decrypt it first (action decrypt with its password)")
            if not reader.decrypt(password):
                raise PdfOpsError(f"{name}: wrong password" if password else f"{name} needs its password")
        count = len(reader.pages)
    except PdfReadError as error:
        raise PdfOpsError(f"{name} could not be read: {error}") from None
    except NotImplementedError as error:              # an encryption pypdf does not know
        raise PdfOpsError(f"{name}: {error}") from None
    if count > MAX_PAGES:
        raise PdfOpsError(f"{name}: {count:,} pages, more than {MAX_PAGES:,}")
    return reader


def is_encrypted(data: bytes) -> bool:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        return bool(PdfReader(io.BytesIO(data), strict=False).is_encrypted)
    except PdfReadError as error:
        raise PdfOpsError(f"the PDF could not be read: {error}") from None


def is_signed(data: bytes) -> bool:
    """True when a signature field holds a signature (any rewrite of the file breaks it); False when unreadable."""
    if b"/Sig" not in data and b"/ObjStm" not in data:      # no signature field, and no compressed object to hide one
        return False
    return _signed_fields(data)


def _signed_fields(data: bytes) -> bool:
    try:
        fields = open_pdf(data).get_fields() or {}
    except PdfOpsError:
        return False
    return any(entry.get("/FT") == "/Sig" and entry.get("/V") is not None for entry in fields.values())


def to_bytes(writer) -> bytes:
    if len(writer.pages) > MAX_PAGES:
        raise PdfOpsError(f"the result would have {len(writer.pages):,} pages, more than {MAX_PAGES:,}")
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def page_count(data: bytes) -> int:
    return len(open_pdf(data).pages)

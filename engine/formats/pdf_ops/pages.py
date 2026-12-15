"""
Merge, split and rotate, with the bookmarks (the outline) kept where their pages go.

  merge(inputs, bookmark_files)   [(name, bytes)] in order -> one PDF; every input's outline kept (its destinations
                                  moved to the new pages); bookmark_files: one top bookmark per input, its outline
                                  under it
  split(data, ranges, every)      the parts: one per range text ("1-3", "4-", ...) or one per `every` pages; each
                                  part keeps the bookmarks of its own pages
  rotate(data, degrees, pages)    the pages turned by a multiple of 90 degrees (clockwise), the others unchanged
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from engine.formats.pdf_ops import MAX_PAGES, PdfOpsError, open_pdf, page_ranges, to_bytes


@dataclass
class Part:
    label: str                 # "1-3", "4-10": the pages of the original, for the file name
    data: bytes
    pages: int
    bookmarks: int


# --------------------------------------------------------------------------- #
# Outline copying (the bookmarks of the pages a result keeps)
# --------------------------------------------------------------------------- #

def _first_page(reader, items, mapping: dict[int, int]) -> int | None:
    """The new page of the first bookmark in `items` (nested lists included) whose page is kept."""
    for item in items:
        if isinstance(item, list):
            found = _first_page(reader, item, mapping)
        else:
            found = mapping.get(reader.get_destination_page_number(item))
        if found is not None:
            return found
    return None


def copy_outline(reader, writer, mapping: dict[int, int], items=None, parent=None) -> int:
    """
    The reader's bookmarks whose pages are kept (`mapping`: old page index -> new one), with their nesting; a parent
    whose own page is gone but whose children stay points at its first kept child. Returns how many were copied.
    """
    items = reader.outline if items is None else items
    copied, index = 0, 0
    while index < len(items):
        item = items[index]
        children = items[index + 1] if index + 1 < len(items) and isinstance(items[index + 1], list) else None
        index += 2 if children is not None else 1
        if isinstance(item, list):                    # children with no parent of their own: kept at this level
            copied += copy_outline(reader, writer, mapping, item, parent)
            continue
        page = mapping.get(reader.get_destination_page_number(item))
        if page is None and children is not None:
            page = _first_page(reader, children, mapping)
        if page is None:
            continue
        added = writer.add_outline_item(str(item.title or ""), page, parent=parent)
        copied += 1
        if children is not None:
            copied += copy_outline(reader, writer, mapping, children, added)
    return copied


def _count(items) -> int:
    return sum(_count(item) if isinstance(item, list) else 1 for item in items)


# --------------------------------------------------------------------------- #
# Merge, split, rotate
# --------------------------------------------------------------------------- #

def merge(inputs: list[tuple[str, bytes]], bookmark_files: bool = False) -> tuple[bytes, int, int]:
    """(the merged PDF, its pages, its bookmarks)."""
    from pypdf import PdfWriter

    if len(inputs) < 2:
        raise PdfOpsError("merge needs at least two PDFs")
    writer = PdfWriter()
    total = 0
    for name, data in inputs:
        reader = open_pdf(data, name)
        start = len(writer.pages)
        if start + len(reader.pages) > MAX_PAGES:
            raise PdfOpsError(f"the merged PDF would have more than {MAX_PAGES:,} pages")
        writer.append(reader, import_outline=False)
        parent = writer.add_outline_item(name, start) if bookmark_files else None
        total += copy_outline(reader, writer, {index: start + index for index in range(len(reader.pages))},
                              parent=parent) + (1 if bookmark_files else 0)
    return to_bytes(writer), len(writer.pages), total


def _label(text: str, pages: list[int]) -> str:
    """The pages of a part for its file name: 4-10 for a run (also when given as "4-"), else the text given."""
    if pages and pages == list(range(pages[0], pages[-1] + 1)):
        return f"{pages[0] + 1}-{pages[-1] + 1}" if len(pages) > 1 else str(pages[0] + 1)
    return re.sub(r"[^0-9-]+", "_", text).strip("_") or "part"


def split(data: bytes, ranges=None, every: int | None = None) -> list[Part]:
    """The parts of the PDF: one per range text, or one per `every` pages (ranges win when both are given)."""
    from pypdf import PdfWriter

    reader = open_pdf(data)
    count = len(reader.pages)
    if ranges:
        texts = [ranges] if isinstance(ranges, str) else [str(text) for text in ranges]
        groups = [(text.strip(), page_ranges(text, count)) for text in texts if str(text).strip()]
    elif every:
        size = int(every)
        if size < 1:
            raise PdfOpsError("every: a number of pages from 1")
        groups = [(f"{start + 1}-{min(start + size, count)}", list(range(start, min(start + size, count))))
                  for start in range(0, count, size)]
    else:
        raise PdfOpsError("split needs ranges (e.g. [\"1-3\", \"4-\"]) or every (pages per part)")
    if not groups:
        raise PdfOpsError("split: no range given")
    parts = []
    for label, pages in groups:
        writer = PdfWriter()
        for page in pages:
            writer.add_page(reader.pages[page])
        bookmarks = copy_outline(reader, writer, {old: new for new, old in enumerate(pages)})
        parts.append(Part(_label(label, pages), to_bytes(writer), len(pages), bookmarks))
    return parts


def rotate(data: bytes, degrees: int, pages=None) -> tuple[bytes, int]:
    """(the PDF with the chosen pages turned clockwise by `degrees`, how many pages turned)."""
    from pypdf import PdfWriter
    from pypdf.generic import NameObject, NumberObject

    try:
        degrees = int(degrees)
    except (TypeError, ValueError):
        raise PdfOpsError("degrees: 90, 180, 270 or -90") from None
    if degrees % 90:
        raise PdfOpsError("degrees: a multiple of 90 (90, 180, 270, -90)")
    reader = open_pdf(data)
    chosen = page_ranges(pages or "", len(reader.pages))
    writer = PdfWriter(clone_from=reader)
    for index in chosen:
        page = writer.pages[index]           # /Rotate kept in 0-270 (pypdf's rotate() leaves 360 after +270 +90)
        page[NameObject("/Rotate")] = NumberObject((int(page.rotation or 0) + degrees) % 360)
    return to_bytes(writer), len(chosen)


def outline_size(data: bytes) -> int:
    """How many bookmarks the PDF has (nested ones included)."""
    return _count(open_pdf(data).outline)

"""
The .pptx export of the slides kind, through python-pptx ONLY when it is already installed (never installed here).

  missing_pptx()                None, or the "not installed" message with how to install it
  build_pptx(title, deck, source)   ExportResult with the .pptx bytes: a 16:9 deck drawn by slides_pptx_build.py
                                (layouts, theme colours and fonts, lists, images, speaker notes)
  pptx_to_markdown(data)        the slides.md outline of a .pptx (import): per slide its title as "# ", the text of
                                its other shapes as bullets with their levels, tables as pipe tables, the notes as
                                "Note:", slides separated by "---"
"""

from __future__ import annotations

import importlib.util
import io
import re

from engine.assistant.artifacts.kinds.base import ExportResult, slug

PPTX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
NOT_INSTALLED = ("python-pptx is not installed, so a .pptx cannot be made. Install it into CarlEgid's Python with "
                 "`python -m pip install python-pptx` (CarlEgid never installs it by itself); the PDF export and "
                 "the browser's Print work without it.")

_HEADING = re.compile(r"^ {0,3}#{1,6}\s+")
_ITEM = re.compile(r"^( *)(?:[-*+]|\d{1,9}[.)])\s+(?:\[[ xX]\]\s+)?")
_MARKS = re.compile(r"\*\*|__|~~|==|`|(?<!\w)[*_](?=\S)|(?<=\S)[*_](?!\w)")
_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")


def missing_pptx() -> str | None:
    return None if importlib.util.find_spec("pptx") else NOT_INSTALLED


def _plain(text: str) -> str:
    return _MARKS.sub("", _LINK.sub(r"\1", text)).strip()


def body_lines(markdown: str) -> list[tuple[int, str]]:
    """(list level, plain text) of a slide body, the title heading and fence markers left out."""
    lines, first_heading = [], True
    for line in markdown.splitlines():
        if not line.strip() or line.strip().startswith(("```", "~~~", "$$")) or line.strip() == "---":
            continue
        if _HEADING.match(line):
            if first_heading:
                first_heading = False
                continue
            lines.append((0, _plain(_HEADING.sub("", line))))
            continue
        item = _ITEM.match(line)
        if item:
            lines.append((min(len(item.group(1)) // 2, 4), _plain(line[item.end():])))
        else:
            lines.append((0, _plain(line.lstrip("> "))))
    return lines


def build_pptx(title: str, deck, source=None) -> ExportResult:
    """The .pptx of a deck (slides_model.Deck): its layouts, theme colours and fonts, images and notes
    (slides_pptx_build.py)."""
    missing = missing_pptx()
    if missing:
        return ExportResult(False, message=missing)
    from engine.assistant.artifacts.kinds.slides_layouts import colours
    from engine.assistant.artifacts.kinds.slides_pptx_build import draw

    return ExportResult(True, f"{slug(title, 'slides')}.pptx", PPTX_MEDIA_TYPE,
                        draw(deck, colours(deck), title, source or {}))


def _shape_lines(shape) -> list[str]:
    if getattr(shape, "has_table", False) and shape.has_table:
        rows = [[cell.text.replace("\n", " ").replace("|", "\\|").strip() or " " for cell in row.cells]
                for row in shape.table.rows]
        if not rows:
            return []
        width = max(len(row) for row in rows)
        rows = [row + [" "] * (width - len(row)) for row in rows]
        return ["", "| " + " | ".join(rows[0]) + " |", "|" + " --- |" * width,
                *("| " + " | ".join(row) + " |" for row in rows[1:]), ""]
    if getattr(shape, "shape_type", None) is not None and hasattr(shape, "shapes"):     # a group
        return [line for inner in shape.shapes for line in _shape_lines(inner)]
    if not getattr(shape, "has_text_frame", False) or not shape.has_text_frame:
        return []
    lines = []
    for paragraph in shape.text_frame.paragraphs:
        text = " ".join(paragraph.text.replace("\x0b", " ").split())
        if text:
            lines.append("  " * min(paragraph.level, 4) + "- " + text)
    return lines


def pptx_to_markdown(data: bytes) -> str:
    from pptx import Presentation

    deck = Presentation(io.BytesIO(data))
    parts = []
    for number, page in enumerate(deck.slides, 1):
        title_shape = page.shapes.title
        title = title_shape.text_frame.text.strip().replace("\n", " ") if title_shape is not None else ""
        lines = [f"# {title or f'Slide {number}'}", ""]
        for shape in page.shapes:
            if title_shape is not None and shape.shape_id == title_shape.shape_id:
                continue
            lines += _shape_lines(shape)
        if page.has_notes_slide:
            notes = page.notes_slide.notes_text_frame.text.strip() if page.notes_slide.notes_text_frame else ""
            if notes:
                lines += ["", f"Note: {notes}"]
        parts.append("\n".join(lines).strip())
    return "\n\n---\n\n".join(parts) + "\n"

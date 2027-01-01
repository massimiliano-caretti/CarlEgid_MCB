"""
Helper run in the agent's Python environment (not in the engine).

Applies fonts and sizes to a .docx document produced by pandoc:
Normal/Body Text styles, headings, captions; sets the margins.

Usage:
    python docx_styler.py <file.docx> <body_font> <heading_font> <size_pt>
"""

import sys

from docx import Document
from docx.oxml.ns import qn
from docx.shared import Cm, Pt

BODY_STYLES = ("Normal", "Body Text", "First Paragraph", "Compact", "Block Text")
HEADING_STYLES = ("Title", "Subtitle", "Heading 1", "Heading 2", "Heading 3", "Heading 4")
CAPTION_STYLES = ("Caption", "Image Caption", "Table Caption")


def set_style_font(style, font_name: str, size_pt: float | None = None) -> None:
    style.font.name = font_name
    # Also needed for East Asian characters and for Word on Windows
    rpr = style.element.get_or_add_rPr()
    fonts = rpr.find(qn("w:rFonts"))
    if fonts is None:
        fonts = rpr.makeelement(qn("w:rFonts"), {})
        rpr.append(fonts)
    for attribute in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
        fonts.set(qn(attribute), font_name)
    if size_pt:
        style.font.size = Pt(size_pt)


def style_document(path: str, body_font: str, heading_font: str, size_pt: float) -> None:
    document = Document(path)
    names = {style.name for style in document.styles}
    for name in BODY_STYLES:
        if name in names:
            set_style_font(document.styles[name], body_font, size_pt)
    for name in HEADING_STYLES:
        if name in names:
            set_style_font(document.styles[name], heading_font)
    for name in CAPTION_STYLES:
        if name in names:
            set_style_font(document.styles[name], body_font, max(size_pt - 2, 8))
    for section in document.sections:
        section.left_margin = section.right_margin = Cm(2.5)
        section.top_margin = section.bottom_margin = Cm(2.5)
    document.save(path)


if __name__ == "__main__":
    style_document(sys.argv[1], sys.argv[2], sys.argv[3], float(sys.argv[4]))
    print("ok")

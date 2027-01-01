"""
A small PDF content-stream interpreter (pypdf parses the operators; the geometry is computed here).

What it tracks, page by page and inside form XObjects (recursively, bounded):
  graphics state   q / Q, cm, the fill colour (g, rg, k, sc / scn with the colour space's component count), the
                   path being built (re, m, l, c, v, y, h) and its fills (f, F, f*, B, B*, b, b*);
  text             BT / ET, Tf, Tc, Tw, Tz, TL, Ts, Tr, Td, TD, Tm, T*, Tj, TJ, ' and ": every glyph with its code bytes,
                   its Unicode text (ToUnicode CMap, else the font encoding), its advance (the font widths: /Widths,
                   CID /W, the 14 core fonts' metrics) and its box on the page;
  marked content   BDC /OC ... EMC and forms with /OC: the content of optional-content layers that are OFF by default;
  images           Do of an image XObject and inline images: the box they cover.

Each glyph knows the unit (page or form stream) and the index of the operator that drew it, so a redaction can rewrite
exactly those operators: a removed glyph becomes a TJ displacement of the same width (the remaining text keeps its
place, the removed text is gone from the file), see rewrite_unit().

Limits: Type0 fonts are read as 2-byte codes (Identity-H / UCS-2 CMaps, what writers produce in practice); vertical
writing and Type3 glyph shapes are approximated by the font size; clipping paths are ignored. Bounded: operators per
stream, form nesting depth.
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: geometry, fonts, drawing. Every name of the old module stays importable from here: its
# imports, then its definitions (re-exports).
import re
from dataclasses import dataclass, field

from engine.formats.legal_documents.pdf_content.geometry import (
    CLEAR_OPERATORS, DEFAULT_WIDTH, FILL_OPERATORS, IDENTITY, MAX_FORM_DEPTH, MAX_OPERATORS, SHOW_OPERATORS,
    _number, _raw_bytes, _resolve, apply, area, bounds, center_inside, intersection, is_dark, is_white, luminance,
    mul, transform_box,
)
from engine.formats.legal_documents.pdf_content.fonts import (
    FontInfo, MAX_TO_UNICODE, _core_widths, _encoding_table, _glyph_char, _hex_bytes, _utf16, parse_to_unicode,
)
from engine.formats.legal_documents.pdf_content.drawing import (
    Fill, Glyph, ImageDraw, Interpreter, PageScan, StreamUnit, TextRun, _color_from, _ocg_hidden, _tj_array,
    hidden_layers, rewrite_unit, scan_document,
)

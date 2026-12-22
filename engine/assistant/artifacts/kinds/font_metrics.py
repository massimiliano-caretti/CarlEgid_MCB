"""
A text's width and its lines where no browser measures it: the .pptx's shrink on overflow (slides_pptx_build.py),
which gives a long text the size at which PowerPoint, Keynote or Impress shows it whole in its box, as the page's own
fit (assets/slides_fit.js, measured in the browser) does on the screen.

The letters' advance widths come from font_metrics_table.py (written by scripts/dev/font_metrics.py from fonts that
stand in, a little wide, for the ones a .pptx names: Liberation Sans, Arial's metrics, for Calibri; Noto Serif for
Georgia), so a measure errs toward a smaller type, never toward a cut line. A letter outside ASCII is measured as the
letter it decomposes to (è as e), a wide one (CJK, Hangul, full-width) as 1 em, any other as a wide Latin letter.

  face(font_name, bold)               "sans" | "sans_bold" | "serif" | "serif_bold" | "mono": the table a font uses
  width(text, size, face)             the text's advance, in the size's units
  wrap(parts, room, size)             the lines a box `room` wide makes of a paragraph ([(text, face)], its runs),
                                      as an office program breaks them: whole words, a word longer than a line cut
                                      by letters
  LINE                                a line's height in em (single spacing; Calibri's own is 1.22)
"""

from __future__ import annotations

import unicodedata
from functools import lru_cache

from engine.assistant.artifacts.kinds import font_metrics_table

LINE = 1.22
OTHER, WIDE, MONO = 0.72, 1.0, 0.6
SERIF_FONTS = ("georgia", "times", "cambria", "garamond", "palatino", "book antiqua", "iowan", "serif", "baskerville")
MONO_FONTS = ("consolas", "courier", "mono", "menlo")
_TABLES = {name: tuple(int(value) / 1000 for value in getattr(font_metrics_table, name.upper()).split())
           for name in ("sans", "sans_bold", "serif", "serif_bold")}


def face(font_name: str, bold: bool = False) -> str:
    name = (font_name or "").lower()
    if any(word in name for word in MONO_FONTS):
        return "mono"
    family = "serif" if any(word in name for word in SERIF_FONTS) else "sans"
    return family + ("_bold" if bold else "")


def _wide(char: str) -> bool:
    code = ord(char)
    return code >= 0x1100 and (code <= 0x115F or 0x2E80 <= code <= 0xA4CF or 0xAC00 <= code <= 0xD7A3
                               or 0xF900 <= code <= 0xFAFF or 0xFF00 <= code <= 0xFF60)


@lru_cache(maxsize=4096)
def _letter(char: str, name: str) -> float:
    if name == "mono":
        return WIDE if _wide(char) else MONO
    table = _TABLES[name]
    code = ord(char)
    if 32 <= code <= 126:
        return table[code - 32]
    if _wide(char):
        return WIDE
    base = unicodedata.normalize("NFD", char)[:1]
    if base and 32 <= ord(base) <= 126:
        return table[ord(base) - 32]
    return OTHER


def width(text: str, size: float, name: str = "sans") -> float:
    return sum(_letter(char, name) for char in text) * size


def wrap(parts: list[tuple[str, str]] | str, room: float, size: float, name: str = "sans") -> list[str]:
    """The lines of `parts` ([(text, face)]: a paragraph's runs, bold ones in a bold face; or one text in `name`)."""
    if isinstance(parts, str):
        parts = [(parts, name)]
    words: list[tuple[str, str, bool]] = []               # (a piece of a word, its face, a space before it)
    gap = True
    for text, own in parts:
        for at, piece in enumerate(text.split(" ")):
            gap = gap or at > 0
            if piece:
                words.append((piece, own, gap and bool(words)))
                gap = False
    lines: list[str] = []
    line, used = "", 0.0
    for piece, own, spaced in words:
        wide, space = width(piece, size, own), (_letter(" ", own) * size if spaced else 0.0)
        if not line or used + space + wide <= room:
            if line or wide <= room:
                line, used = line + (" " if spaced and line else "") + piece, used + (space if line else 0) + wide
                continue
        if line:
            lines.append(line)
        line, used = "", 0.0
        while wide > room and len(piece) > 1:                 # a word longer than the line: cut by letters
            cut = 1
            while cut < len(piece) and width(piece[:cut + 1], size, own) <= room:
                cut += 1
            lines.append(piece[:cut])
            piece = piece[cut:]
            wide = width(piece, size, own)
        line, used = piece, wide
    lines.append(line)
    return lines

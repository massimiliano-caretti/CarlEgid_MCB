"""RTF documents."""

from __future__ import annotations

import re
from pathlib import Path


from engine.knowledge.loaders.documents.model import LINES_PER_TEXT_SECTION, LoadedDocument, Section


RTF_TOKEN = re.compile(r"\\([a-z]{1,32})(-?\d{1,10})? ?|\\'([0-9a-f]{2})|\\([^a-z])|([{}])|([^\\{}]+)", re.IGNORECASE)
RTF_DESTINATIONS = {"fonttbl", "colortbl", "stylesheet", "info", "pict", "header", "footer", "headerl", "headerr",
                    "footerl", "footerr", "xe", "tc", "object", "generator", "themedata", "colorschememapping",
                    "latentstyles", "datastore", "fldinst", "listtable", "listoverridetable", "rsidtbl", "revtbl"}
RTF_SYMBOLS = {"\\": "\\", "{": "{", "}": "}", "~": " ", "-": "", "_": "-", "\n": "\n", "\r": ""}


def rtf_text(data: str) -> str:
    """Plain text of an RTF document: control words dropped, groups of metadata skipped, escapes decoded."""
    pieces: list[str] = []
    stack: list[bool] = []
    ignorable = False
    skip_fallback = 0
    for match in RTF_TOKEN.finditer(data):
        word, argument, hexa, symbol, brace, text = match.groups()
        if brace == "{":
            stack.append(ignorable)
        elif brace == "}":
            ignorable = stack.pop() if stack else False
        elif ignorable:
            continue
        elif hexa:
            if skip_fallback:
                skip_fallback -= 1
            else:
                pieces.append(bytes.fromhex(hexa).decode("cp1252", errors="replace"))
        elif symbol is not None:
            if symbol == "*":
                ignorable = True
            else:
                pieces.append(RTF_SYMBOLS.get(symbol, ""))
        elif word:
            lowered = word.lower()
            if lowered in RTF_DESTINATIONS:
                ignorable = True
            elif lowered in ("par", "line", "sect", "page", "row"):
                pieces.append("\n")
            elif lowered == "tab":
                pieces.append("\t")
            elif lowered == "cell":
                pieces.append(" | ")
            elif lowered == "u" and argument:
                pieces.append(chr(int(argument) % 65536))
                skip_fallback = 1
        elif text:
            clean = text.replace("\r", "").replace("\n", "")
            if skip_fallback and clean:
                clean, skip_fallback = clean[1:], 0
            pieces.append(clean)
    return re.sub(r"[ \t]+\n", "\n", "".join(pieces)).strip()


def load_rtf_document(path: Path) -> LoadedDocument:
    text = rtf_text(path.read_text(encoding="utf-8", errors="replace"))
    lines = text.splitlines()
    sections = []
    for start in range(0, len(lines), LINES_PER_TEXT_SECTION):
        piece = "\n".join(lines[start:start + LINES_PER_TEXT_SECTION])
        if piece.strip():
            sections.append(Section(piece, f"lines {start + 1}-{min(start + LINES_PER_TEXT_SECTION, len(lines))}"))
    if not sections:
        # An RTF variant the plain reader gets nothing from (old Word/Mac writers, embedded objects): LibreOffice
        from engine.formats.common.programs import has_program

        if has_program("libreoffice"):
            from engine.knowledge.loaders.office import load_libreoffice_document

            return load_libreoffice_document(path)
    return LoadedDocument(sections, extractor="rtf")

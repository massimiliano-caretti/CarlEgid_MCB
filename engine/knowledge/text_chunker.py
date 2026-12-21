"""
Splitting of the text into fragments ("chunks") suited to semantic search.

Chunks of about CHUNK_CHARS characters with a small overlap,
split preferably at blank lines or sentence ends, keeping the position
(page/lines/slide) of the source section for the citations. A chunk that
continues a Markdown table repeats the table's header rows (table_header).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from engine.knowledge.loaders.documents import Section

CHUNK_CHARS = 1200
OVERLAP_CHARS = 150
MIN_CHUNK_CHARS = 40


@dataclass
class Chunk:
    text: str
    location: str


def _split_point(text: str, limit: int) -> int:
    """'Natural' cutting point before the limit (blank line, end of line, end of sentence)."""
    for separator in ("\n\n", "\n", ". "):
        index = text.rfind(separator, int(limit * 0.5), limit)
        if index != -1:
            return index + len(separator)
    return limit


TABLE_ROW = re.compile(r"^\|.*\|\s*$")
TABLE_SEPARATOR = re.compile(r"^\|(?:\s*:?-{3,}:?\s*\|)+\s*$")


def table_header(text: str) -> str:
    """
    The header rows (title row and separator) of the Markdown table the end of `text` falls into, with a trailing
    newline; "" when the text does not end inside a table. A chunk that continues a table starts with them, so
    every chunk of a long table says what its columns are (document_loaders.markdown_table).
    """
    lines = text.rstrip("\n").splitlines()
    if not lines or not TABLE_ROW.match(lines[-1]):
        return ""
    top = len(lines) - 1
    while top > 0 and TABLE_ROW.match(lines[top - 1]):
        top -= 1
    block = lines[top:]
    if len(block) >= 3 and TABLE_SEPARATOR.match(block[1]):
        return f"{block[0]}\n{block[1]}\n"
    return ""


def chunk_sections(sections: list[Section]) -> list[Chunk]:
    chunks = []
    for section in sections:
        _chunk_text(section.text.strip(), section.location, chunks)
    return chunks


def _chunk_text(text: str, location: str, chunks: list[Chunk]) -> None:
    """
    One section's chunks. A cursor walks the text instead of copying what is left after every chunk (a 2-million
    character section: 126.6 -> about 6 ms, performance study 2026-12-21); the chunks are the same as the copying
    version's (tests/unit/knowledge/test_text_chunker_cursor.py). Only a chunk that continues a Markdown table
    starts again on a new string, since it gets the table's header in front.
    """
    pos, end = 0, len(text)
    while pos < end:
        if end - pos <= CHUNK_CHARS:
            piece, pos = text[pos:], end
        else:
            window = text[pos:pos + CHUNK_CHARS]                # _split_point looks only before the limit
            cut = _split_point(window, CHUNK_CHARS)
            piece = window[:cut]
            header = table_header(piece)
            if header:
                # Inside a table: continue at the row boundary (no overlap of half rows), header repeated
                rest = text[pos + cut:].lstrip()
                if rest and not rest.startswith(header):
                    rest = header + rest
                text, pos, end = rest, 0, len(rest)
            else:
                pos += max(cut - OVERLAP_CHARS, 1)
                while pos < end and text[pos].isspace():        # str.lstrip() of the rest, without copying it
                    pos += 1
        if len(piece.strip()) >= MIN_CHUNK_CHARS:
            chunks.append(Chunk(piece.strip(), location))


# --------------------------------------------------------------------------- #
# Source code: one chunk per function/class
# --------------------------------------------------------------------------- #

MAX_CODE_CHUNK_CHARS = CHUNK_CHARS * 2


def chunk_code(path, text: str) -> list[Chunk]:
    """
    Splits a code file at the boundaries of its symbols (functions, classes, methods of long classes):
    every chunk is a unit of meaning, with the name of the symbol in the position for the citations.
    Empty list if the language is not recognised (the normal splitting is used).
    """
    from engine.coding.analysis.code_map import file_symbols

    symbols = file_symbols(path)
    if not symbols:
        return []
    lines = text.splitlines()
    # Boundaries: top-level symbols; inside classes that are too long also the methods
    top = [s for s in symbols if s.depth == 0]
    boundaries = []
    for index, symbol in enumerate(top):
        end = (top[index + 1].line - 1) if index + 1 < len(top) else len(lines)
        size = sum(len(line) + 1 for line in lines[symbol.line - 1:end])
        methods = [s for s in symbols if s.depth == 1 and symbol.line < s.line <= end]
        if size > MAX_CODE_CHUNK_CHARS and methods:
            boundaries.append((symbol.line, symbol.signature))
            boundaries += [(m.line, f"{symbol.name}.{m.signature}") for m in methods]
        else:
            boundaries.append((symbol.line, symbol.signature))
    chunks = []
    header_end = boundaries[0][0] - 1
    if header_end > 0:
        boundaries.insert(0, (1, "header (imports and constants)"))
    for index, (start, label) in enumerate(boundaries):
        end = (boundaries[index + 1][0] - 1) if index + 1 < len(boundaries) else len(lines)
        body = "\n".join(lines[start - 1:end]).strip()
        if len(body) < MIN_CHUNK_CHARS:
            continue
        location = f"lines {start}-{end} · {label[:80]}"
        if len(body) <= MAX_CODE_CHUNK_CHARS:
            chunks.append(Chunk(body, location))
        else:                                   # huge symbol: split into pieces, same label
            chunks += [Chunk(c.text, location) for c in chunk_sections([Section(body, location)])]
    return chunks


# --------------------------------------------------------------------------- #
# Contextual chunk headers
# --------------------------------------------------------------------------- #

def contextual_header(title: str, location: str, date: str = "") -> str:
    """
    One line prepended to every chunk before it is embedded and indexed for full-text search: document title,
    section path (the citation position: page, heading path, slide...) and date. A chunk alone often lacks
    what it is about ("the deadline is March 3"): the header carries it.
    """
    parts = [part.strip() for part in (title, location) if part and part.strip()]
    header = " — ".join(parts)
    return f"{header} ({date})" if date and header else header or date

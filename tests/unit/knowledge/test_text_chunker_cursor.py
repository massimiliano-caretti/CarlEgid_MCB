"""
PERF-4 (performance study 2026-12-21): chunk_sections walks a cursor over the text instead of copying the rest after
every chunk. The chunks must be exactly those of the copying version kept below as the reference.
"""

from __future__ import annotations

import random
import time

import pytest

from engine.knowledge import text_chunker as tc
from engine.knowledge.loaders.documents import Section


def reference(sections):
    """The copying version (G:001.0766), word for word."""
    chunks = []
    for section in sections:
        text = section.text.strip()
        while text:
            if len(text) <= tc.CHUNK_CHARS:
                piece, text = text, ""
            else:
                cut = tc._split_point(text, tc.CHUNK_CHARS)
                header = tc.table_header(text[:cut])
                if header:
                    piece, text = text[:cut], text[cut:].lstrip()
                    if text and not text.startswith(header):
                        text = header + text
                else:
                    piece, text = text[:cut], text[max(cut - tc.OVERLAP_CHARS, 1):].lstrip()
            if len(piece.strip()) >= tc.MIN_CHUNK_CHARS:
                chunks.append(tc.Chunk(piece.strip(), section.location))
    return chunks


WORDS = ["alpha", "beta", "città", "naïve", "数据", "検索", "Ωmega", "e.g.", "end.", "x", "\u00a0nbsp", "tab\tbed"]


def _prose(rng: random.Random, size: int) -> str:
    out, n = [], 0
    while n < size:
        word = rng.choice(WORDS)
        sep = rng.choice([" ", " ", " ", ". ", "\n", "\n\n", "  ", "\u3000", "\u2028", " \n "])
        out.append(word + sep)
        n += len(word) + len(sep)
    return "".join(out)[:size]


def _table(rng: random.Random, rows: int) -> str:
    head = "| name | value | note |\n|---|---:|:---|\n"
    body = "".join(f"| r{i} | {rng.randint(0, 10**6)} | {_prose(rng, rng.randint(5, 90)).replace('|', ' ')} |\n"
                   for i in range(rows))
    return head + body


def _cases():
    rng = random.Random(20261221)
    cases = [
        "", "   ", "short", "x" * 1199, "x" * 1200, "x" * 1201, "x" * 5000, " " * 3000 + "y" * 3000,
        ("a. " * 2000), ("\n\n".join(["p" * 700] * 9)), "\u3000" * 10 + "数据" * 2000,
        _table(rng, 200), "intro\n\n" + _table(rng, 120) + "\n\nafter the table " * 80,
        _table(rng, 60) + _table(rng, 60),
    ]
    for size in (300, 1500, 2600, 9000, 40000):
        for _ in range(12):
            text = _prose(rng, size)
            if rng.random() < 0.3:
                at = rng.randint(0, len(text))
                text = text[:at] + "\n" + _table(rng, rng.randint(3, 80)) + text[at:]
            cases.append(text)
    return cases


@pytest.mark.parametrize("index", range(len(_cases())))
def test_the_cursor_gives_the_same_chunks_as_the_copying_version(index):
    text = _cases()[index]
    sections = [Section(text=text, location="p. 3"), Section(text=text[::-1], location="slide 2")]
    assert tc.chunk_sections(sections) == reference(sections)


def test_a_long_section_is_chunked_in_linear_time():
    text = _prose(random.Random(7), 2_000_000)
    sections = [Section(text=text, location="")]
    start = time.perf_counter()
    got = tc.chunk_sections(sections)
    cursor = time.perf_counter() - start
    start = time.perf_counter()
    want = reference(sections)
    copying = time.perf_counter() - start
    assert got == want
    assert cursor < copying / 3, (cursor, copying)

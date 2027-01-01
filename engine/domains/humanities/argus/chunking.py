"""
Sentence-aware chunks of a long text with an overlap of whole sentences (docs/ARGUS.md section 3). Each chunk
knows its offsets in the original text, so a quote found in a chunk has global offsets.
"""

from __future__ import annotations

from dataclasses import dataclass

from engine.domains.humanities.argus.lexical import WORD, sentences_of

DEFAULT_WORDS = 450
OVERLAP_SENTENCES = 1


@dataclass(frozen=True)
class Chunk:
    index: int
    start: int
    end: int
    text: str


def chunks(text: str, max_words: int = DEFAULT_WORDS, overlap: int = OVERLAP_SENTENCES) -> list[Chunk]:
    """Consecutive runs of sentences of about max_words words; the last `overlap` sentences repeat in the next."""
    spans = sentences_of(text) or ([(0, len(text))] if text.strip() else [])
    counts = [len(WORD.findall(text[start:end])) for start, end in spans]
    result: list[Chunk] = []
    first = 0
    while first < len(spans):
        last, words = first, 0
        while last < len(spans) and (words + counts[last] <= max_words or last == first):
            words += counts[last]
            last += 1
        start, end = spans[first][0], spans[last - 1][1]
        result.append(Chunk(len(result), start, end, text[start:end]))
        if last >= len(spans):
            break
        first = max(first + 1, last - overlap)
    return result

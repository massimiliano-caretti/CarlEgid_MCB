"""
FEAT-6: one indexed document read whole, beside the passage search (the read_document tool).

    matching(knowledge, owner, name, only_source, collection_id, owner_view)
                          the indexed files of the chat's scope whose path contains `name` (the same scope as
                          search_documents: a shared project's folder, the chat's collection, a collection's
                          excluded files hidden from its members), the exact file name first
    text_of(knowledge, file_id)
                          the file's indexed text in order, the overlap between consecutive chunks removed (the
                          chunker repeats up to OVERLAP_CHARS of the previous chunk), with no re-reading of the file
    page(text, start, limit)
                          `limit` characters from `start`, cut at a paragraph or line end when one is near, and the
                          offset to continue from (None at the end)

One SQL query per call, no embedding, no model: a 300-page document (about 1,000 chunks) is joined in a few
milliseconds.
"""

from __future__ import annotations

from pathlib import PurePath
from typing import Any

from engine.knowledge.text_chunker import OVERLAP_CHARS

MAX_MATCHES = 20
MIN_OVERLAP = 12                  # a shorter common edge is a coincidence, not the chunker's overlap
OVERLAP_WINDOW = OVERLAP_CHARS + 60


def matching(knowledge: Any, owner: str | None, name: str, only_source: str | None, collection_id: str | None,
             owner_view: bool) -> list[dict[str, Any]]:
    """The files of the chat's scope whose path contains `name` ([] when none), the exact file name first."""
    wanted = str(name or "").strip()
    if not wanted:
        return []
    allowed = {only_source} if only_source else knowledge.collection_source_ids(collection_id, owner)
    if allowed is not None and not allowed:
        return []
    rows = knowledge.files_named(owner, wanted, allowed)
    hidden = knowledge.collection_exclusions(collection_id) if collection_id and not only_source and not owner_view \
        else set()
    rows = [row for row in rows if row["path"] not in hidden]
    exact = wanted.lower()
    rows.sort(key=lambda row: (PurePath(row["path"]).name.lower() != exact,
                               PurePath(row["path"]).stem.lower() != exact))
    return rows[:MAX_MATCHES]


def joined(chunks: list[str]) -> str:
    """The chunks as one text, each chunk's repeat of the previous one's end removed."""
    if not chunks:
        return ""
    parts = [chunks[0]]
    for chunk in chunks[1:]:
        tail = parts[-1][-OVERLAP_WINDOW:]
        cut = 0
        for size in range(min(len(tail), len(chunk)), MIN_OVERLAP - 1, -1):
            if tail.endswith(chunk[:size]):
                cut = size
                break
        rest = chunk[cut:]
        if cut == 0 and not parts[-1].endswith(("\n", " ")) and not rest.startswith(("\n", " ")):
            parts.append("\n")
        parts.append(rest)
    return "".join(parts)


def text_of(knowledge: Any, file_id: str) -> str:
    return joined(knowledge.file_chunk_texts(file_id))


def page(text: str, start: int, limit: int) -> tuple[str, int | None]:
    """(the part of `text` from `start`, at most `limit` characters, the offset of the rest or None)."""
    start = max(0, min(int(start or 0), len(text)))
    end = start + max(1, limit)
    if end >= len(text):
        return text[start:], None
    for separator in ("\n\n", "\n", ". "):
        found = text.rfind(separator, start + limit // 2, end)
        if found > 0:
            end = found + len(separator)
            break
    return text[start:end], end


__all__ = ["joined", "matching", "page", "text_of"]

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
    small_documents(knowledge, collection, owner_view, default_limit, total_chars, found, floor)
                          a collection's whole small documents (its "whole_small_documents" switch, off by default):
                          the documents of the collection up to its limit in characters, as SearchHits marked `whole`
                          for the automatic document context of the turn, in place of their passages. The documents
                          the turn's search found come first (their best score), then the others, shortest first,
                          while all of them together stay within `total_chars` (the turn's context budget decides
                          after that); a collection's excluded files never reach its members

One SQL query per call, no embedding, no model: a 300-page document (about 1,000 chunks) is joined in a few
milliseconds. The small documents of a collection are found by one query over its chunks, kept until a file of its
folders changes (files_signature).
"""

from __future__ import annotations

import threading
import weakref
from collections import OrderedDict
from pathlib import PurePath
from typing import Any

from engine.knowledge.index_model import SearchHit
from engine.knowledge.text_chunker import OVERLAP_CHARS

MAX_MATCHES = 20
MAX_WHOLE_DOCUMENTS = 8           # whole small documents in one turn's context, at most
CANDIDATES = 64                   # the shortest small documents of a collection kept joined (then the found ones too)
CACHED_SCOPES = 16
_caches: "weakref.WeakKeyDictionary[Any, OrderedDict]" = weakref.WeakKeyDictionary()   # per index: scope -> texts
_cache_lock = threading.Lock()
WHOLE_LOCATION = "whole document"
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


def _whole_texts(knowledge: Any, rows: list[dict], limit: int) -> list[tuple[str, str]]:
    """(path, joined text) of the rows whose text is at most `limit` long, in the rows' order."""
    texts = []
    for row in rows:
        text = text_of(knowledge, row["id"]).strip()
        if text and len(text) <= limit:
            texts.append((row["path"], text))
    return texts


def _scope_texts(knowledge: Any, sources: set[str], limit: int) -> list[tuple[str, str]]:
    """The shortest small documents of the folders, joined: computed again only when a file of the folders changed
    (the query reads every chunk of the scope: ~200 ms for 5,600 chunks, so not at every turn)."""
    key = (frozenset(sources), limit, knowledge.files_signature(sources))
    with _cache_lock:
        cache = _caches.setdefault(knowledge, OrderedDict())
        if key in cache:
            cache.move_to_end(key)
            return cache[key]
    texts = _whole_texts(knowledge, knowledge.small_files(sources, limit, CANDIDATES), limit)
    with _cache_lock:
        cache[key] = texts
        while len(cache) > CACHED_SCOPES:
            cache.popitem(last=False)
    return texts


def small_documents(knowledge: Any, collection: dict | None, owner_view: bool, default_limit: int, total_chars: int,
                    found: dict[str, float] | None = None, floor: float = 0.0) -> list[SearchHit]:
    """
    The whole small documents of a collection whose switch is on ([] when off): `found` = {path: best score} of the
    turn's search (those documents first, with their score), `floor` the score of the others (the search threshold:
    the least relevant for the context budget).
    """
    if not collection or not collection.get("whole_small_documents"):
        return []
    limit = int(collection.get("whole_document_limit") or default_limit or 0)
    sources = knowledge.collection_source_ids(collection["id"], collection.get("user_id"))
    if limit <= 0 or total_chars <= 0 or not sources:
        return []
    hidden = set() if owner_view else knowledge.collection_exclusions(collection["id"])
    found = found or {}
    texts = dict(_scope_texts(knowledge, sources, limit))          # shortest first
    wanted = {path for path in found if path not in texts and path not in hidden}
    if wanted:                                                      # a found document beyond the shortest candidates
        texts.update(_whole_texts(knowledge, knowledge.small_files(sources, limit, len(wanted), wanted), limit))
    order = sorted((path for path in texts if path not in hidden), key=lambda path: -found.get(path, -1.0))
    hits: list[SearchHit] = []
    used = 0
    for path in order:                                              # sorted() is stable: the others stay shortest first
        text = texts[path]
        if len(hits) >= MAX_WHOLE_DOCUMENTS:
            break
        if used + len(text) > total_chars:
            continue
        used += len(text)
        hits.append(SearchHit(text=text, path=path, location=WHOLE_LOCATION, score=round(found.get(path, floor), 4),
                              title=PurePath(path).name, whole=True))
    return hits


__all__ = ["MAX_WHOLE_DOCUMENTS", "WHOLE_LOCATION", "joined", "matching", "page", "small_documents", "text_of"]

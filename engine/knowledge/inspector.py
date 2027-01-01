"""
Document inspector: what the index did with one file, and how a query is ranked.

  inspect_file()  one indexed file: the extractor used, the text quality, the OCR status, the index format, the
                  import report line, and its chunks in order with their contextual header, location (page, lines,
                  slide), size and boundaries (first and last line), so the user can see where a document was cut
  inspect_passage()  the same view opened at one chunk: where a citation without a page (lines, slide, sheet) points
  query_test()    a query run through the real hybrid search (KnowledgeIndex.search with its trace): for every hit the
                  rank it had in the dense (embeddings), BM25 (full-text), exact-term, fused (RRF) and reranked
                  rankings, plus the top of each separate ranking, so it is visible why a chunk came first or was missed

Access (per user, the same rules as search and the citations):
  - a file is inspectable when its folder is the user's own, or is in a collection another user shared with them;
  - a query runs on the user's own documents, one of their folders, or a collection they own or are a member of;
  - anything else is "not found" (None): another user's folders and collections are never inspected or searched.
Nothing here writes to the index; texts are the stored chunks (secrets already redacted at indexing time).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from engine.knowledge.knowledge_index import KnowledgeIndex

PREVIEW_CHARS = 1200               # chunk text shown per chunk (the full text stays in the index)
BOUNDARY_CHARS = 120               # first / last line of a chunk shown as its boundaries
MAX_CHUNKS_PAGE = 200              # chunks returned per request (offset / limit pages through long documents)
PASSAGE_CHUNKS = 3                 # a citation's passage: the chunk before, the chunk itself, the one after
RANKING_TOP = 10                   # entries shown of each separate ranking
RANK_KINDS = ("dense", "bm25", "exact", "fused", "reranked")


def readable_source(index: "KnowledgeIndex", source_id: str | None, user_id: str | None) -> dict[str, Any] | None:
    """The source when the user owns it or reaches a collection that holds it (a member, or through one of their
    groups, PC-4.3) that their groups let them use (FEAT-19); None otherwise."""
    source = index.get_source(source_id) if source_id else None
    if not source:
        return None
    if source["user_id"] == user_id:
        return source
    if index.reached_collections(user_id, source_id=source["id"]):
        return source
    return None


def hidden_paths(index: "KnowledgeIndex", source: dict[str, Any], user_id: str | None) -> set[str]:
    """
    Files of a source this user may not see: none for its owner; for anyone else, the files left out of EVERY
    shared collection that gives them the source (a file visible through one of them is visible).
    """
    if source["user_id"] == user_id:
        return set()
    hidden: set[str] | None = None
    for row in index.reached_collections(user_id, source_id=source["id"]):
        excluded = index.collection_exclusions(row["id"])
        hidden = excluded if hidden is None else hidden & excluded
    return hidden or set()


def _boundary(text: str, last: bool) -> str:
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    if not lines:
        return ""
    line = lines[-1] if last else lines[0]
    return line[-BOUNDARY_CHARS:] if last else line[:BOUNDARY_CHARS]


def inspect_file(index: "KnowledgeIndex", source_id: str, path: str, user_id: str | None, offset: int = 0,
                 limit: int = MAX_CHUNKS_PAGE) -> dict[str, Any] | None:
    """The inspector view of one indexed file (None: not found or not readable by this user)."""
    from engine.knowledge.knowledge_index import INDEX_VERSION

    index._ensure_schema()
    source = readable_source(index, source_id, user_id)
    if source is None or not path or path in hidden_paths(index, source, user_id):
        return None
    report = index._db.query("SELECT status, detail FROM knowledge_import_reports WHERE source_id = ? AND path = ?",
                             (source_id, path))
    rows = index._db.query("SELECT * FROM knowledge_files WHERE source_id = ? AND path = ?", (source_id, path))
    if not rows and not report:
        return None
    offset, limit = max(0, int(offset or 0)), min(max(1, int(limit or MAX_CHUNKS_PAGE)), MAX_CHUNKS_PAGE)
    result: dict[str, Any] = {
        "source_id": source_id, "path": path, "indexed": bool(rows),
        "report": {"status": report[0]["status"], "detail": report[0]["detail"] or ""} if report else None,
        "contextual_headers": bool(getattr(index.options, "contextual_headers", True)),
        "chunks": [], "chunk_count": 0, "offset": offset, "limit": limit,
    }
    if not rows:                                     # read but not indexed (skipped, empty, needs OCR...)
        return result
    file = dict(rows[0])
    total = index._db.query("SELECT COUNT(*) FROM knowledge_chunks WHERE file_id = ?", (file["id"],))[0][0]
    chunks = index._db.query(
        "SELECT chunk_index, location, header, text, embedding IS NOT NULL AS embedded FROM knowledge_chunks "
        "WHERE file_id = ? ORDER BY chunk_index LIMIT ? OFFSET ?", (file["id"], limit, offset))
    result.update({
        "title": file.get("title") or "", "author": file.get("author") or "", "date": file.get("doc_date") or "",
        "extractor": file.get("extractor") or "", "quality": file.get("quality") or "",
        "ocr_status": file.get("ocr_status") or "", "index_version": file.get("index_version"),
        "outdated": int(file.get("index_version") or 1) < INDEX_VERSION, "size": file.get("size"),
        "indexed_at": file.get("indexed_at"), "chunk_count": int(total),
        "chunks": [{"index": int(chunk["chunk_index"]), "location": chunk["location"] or "",
                    "header": chunk["header"] or "", "chars": len(chunk["text"] or ""),
                    "text": (chunk["text"] or "")[:PREVIEW_CHARS], "truncated": len(chunk["text"] or "") > PREVIEW_CHARS,
                    "starts": _boundary(chunk["text"], False), "ends": _boundary(chunk["text"], True),
                    "embedded": bool(chunk["embedded"])} for chunk in chunks],
    })
    return result


def inspect_passage(index: "KnowledgeIndex", chunk_id: str, user_id: str | None) -> dict[str, Any] | None:
    """The inspector view of the document that holds a chunk, from the chunk before it; "passage" is its position.
    None: no such chunk any more (the document was indexed again) or not readable by this user."""
    index._ensure_schema()
    rows = index._db.query("SELECT f.source_id, f.path, c.chunk_index FROM knowledge_chunks c "
                           "JOIN knowledge_files f ON f.id = c.file_id WHERE c.id = ?", (chunk_id,))
    if not rows:
        return None
    row = rows[0]
    found = inspect_file(index, row["source_id"], row["path"], user_id, max(0, int(row["chunk_index"]) - 1),
                         PASSAGE_CHUNKS)
    return None if found is None else {**found, "passage": int(row["chunk_index"])}


def _scope(index: "KnowledgeIndex", user_id: str | None, collection_id: str | None,
           source_id: str | None) -> tuple[str | None, str | None, str | None, set[str]] | None:
    """
    (owner whose documents are searched, collection id, only source id, paths hidden from this user); None when
    not allowed. The hidden paths are the files the owner left out of the shared collection(s) (members only).
    """
    if collection_id:
        collection = index.collection_for_user(collection_id, user_id)
        if collection is None:
            return None
        hidden = index.collection_exclusions(collection_id) if collection["user_id"] != user_id else set()
        return collection["user_id"], collection_id, None, hidden
    if source_id:
        source = readable_source(index, source_id, user_id)
        if source is None:
            return None
        return source["user_id"], None, source_id, hidden_paths(index, source, user_id)
    return user_id, None, None, set()


async def query_test(index: "KnowledgeIndex", query: str, user_id: str | None, collection_id: str | None = None,
                     source_id: str | None = None, top_k: int = 10, rerank: bool = True) -> dict[str, Any] | None:
    """The ranks of a query in every ranking (None: the collection / folder is not the user's)."""
    scope = _scope(index, user_id, collection_id or None, source_id or None)
    if scope is None:
        return None
    owner, collection, only_source, hidden = scope
    trace: dict[str, Any] = {}
    hits = await index.search(query, owner, top_k=max(1, min(int(top_k or 10), 20)), collection_id=collection,
                              only_source_id=only_source, rerank=rerank, trace=trace, owner_view=owner == user_id)
    all_ranks: dict[str, dict[str, int]] = trace.get("all_ranks") or trace.get("ranks") or {}
    if hidden:
        # The trace ranks every candidate, the files left out for this member too: they are never shown
        hits = [hit for hit in hits if hit.path not in hidden]
        candidates = index._chunk_rows(list(all_ranks))
        all_ranks = {cid: ranks for cid, ranks in all_ranks.items()
                     if (candidates.get(cid) or {}).get("path") not in hidden}
    top: dict[str, list[str]] = {}
    for kind in RANK_KINDS:
        ordered = sorted((ranks[kind], cid) for cid, ranks in all_ranks.items() if kind in ranks)
        top[kind] = [cid for _, cid in ordered[:RANKING_TOP]]
    rows = index._chunk_rows(list(dict.fromkeys(cid for ids in top.values() for cid in ids)))

    def entry(cid: str) -> dict[str, Any]:
        row = rows.get(cid) or {}
        return {"chunk_id": cid, "path": row.get("path", ""), "location": row.get("location") or "",
                "header": row.get("header") or "", "text": (row.get("text") or "")[:300],
                "ranks": all_ranks.get(cid, {})}

    return {
        "query": query, "queries": trace.get("queries", [query]), "reranker": trace.get("reranker", ""),
        "hits": [{"chunk_id": hit.chunk_id, "path": hit.path, "location": hit.location, "header": hit.header,
                  "score": hit.score, "text": hit.text[:500], "ranks": all_ranks.get(hit.chunk_id, {})} for hit in hits],
        "rankings": {kind: [entry(cid) for cid in ids] for kind, ids in top.items() if ids},
    }

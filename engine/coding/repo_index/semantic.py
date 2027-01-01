"""
Semantic code search: embeddings of code chunks stored with the repository index (same SQLite database).

Chunks
  - one chunk per function / method (long ones split in windows), and the header of every class / struct / module
    (up to its first member), from the symbols of the index (exact line ranges of the extractors);
  - the lines outside every symbol (module-level code) and the files without symbols: small windows of lines.
  The text embedded is "path / kind name / code" (bounded), so the location and the name help the match.

Storage and freshness
  chunks(file_id, file_hash, model, line range, name, kind, vector float32). A file is up to date when its chunks
  carry its current content hash and the configured embedding model; a re-indexed file loses its chunks
  (RepoIndex._write_batch), so only changed files are embedded again. A file without chunks keeps one empty marker
  row (it is not looked at again until it changes). Changing the embedding model drops every chunk.

When it is built
  In the background (an asyncio task per project, started by search_code / find_related / open_project), only while
  no chat turn is running and only when the embedding model (memory.embedding_model, e.g. bge-m3 via Ollama) fits
  next to the loaded models without evicting the main one (engine/llm/residency/residency.py). It stops as soon as a turn
  starts or the model would evict, and continues later where it stopped (per file). A missing embedding model is
  reported once in the log with the command to install it; nothing is downloaded.

Search
  The query is embedded (only when the embedding model fits, else no semantic search for that call) and compared
  by cosine similarity with the chunks of the up-to-date files. search_code and find_related fuse these results
  with the text matches / the graph results by Reciprocal Rank Fusion (RRF). When the semantic index is not built
  enough (agent.semantic_code_search: off, model missing, coverage below MIN_COVERAGE) the callers degrade to the
  plain text search.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable

from engine.coding.repo_index.index import RepoIndex
from engine.llm.backends import embedding_prompts
from engine.core.service_views import ModelAccess, SettingsView
from engine.storage.sql_transaction import atomic

logger = logging.getLogger(__name__)

MAX_CHUNK_LINES = 60                # a longer function is split in windows of this size
WINDOW_LINES = 40                   # module-level code / files without symbols
MIN_WINDOW_CODE_LINES = 3           # windows with fewer non-blank lines are skipped
CLASS_HEADER_LINES = 30
MAX_CHUNK_CHARS = 1600
MAX_CHUNKS_PER_FILE = 200
MAX_FILE_BYTES = 400_000
EMBED_BATCH = 16
MIN_COVERAGE = 0.5                  # share of the files embedded before the semantic results are used
RRF_K = 60
RETRY_AFTER_S = 120.0               # a build stopped by the residency policy is tried again after this
FAILURE_COOLDOWN_S = 600.0          # the embedding model failed (missing...): not tried again before this
IDLE_POLL_S = 2.0
MAX_BACKGROUND_S = 6 * 3600
CONTAINER_KINDS = {"class", "interface", "struct", "enum", "trait", "impl", "module", "type"}
FUNCTION_KINDS = {"function", "method"}

Embed = Callable[[list[str]], Awaitable[list[list[float]]]]
Continue = Callable[[], Awaitable[bool]]


@dataclass
class Chunk:
    start: int
    end: int
    name: str
    kind: str
    text: str


@dataclass
class ChunkHit:
    path: str
    start: int
    end: int
    name: str
    kind: str
    score: float


# --------------------------------------------------------------------------- #
# Chunking
# --------------------------------------------------------------------------- #

def _windows(lines: list[str], start: int, end: int, size: int) -> list[tuple[int, int]]:
    """1-based inclusive windows covering [start, end] with at least MIN_WINDOW_CODE_LINES code lines each."""
    found = []
    line = start
    while line <= end:
        last = min(end, line + size - 1)
        code = sum(1 for number in range(line, last + 1) if 0 < number <= len(lines) and lines[number - 1].strip())
        if code >= MIN_WINDOW_CODE_LINES:
            found.append((line, last))
        line = last + 1
    return found


def chunk_file(path: str, text: str, symbols: list[dict]) -> list[Chunk]:
    """Chunks of one file from its symbols (dicts with name, kind, line, end_line, container)."""
    lines = text.split("\n")  # "\n" only, as the line numbers count (review 2026-10-29)
    lines = lines[:-1] if lines[-1] == "" else lines
    if not lines:
        return []
    covered = [False] * (len(lines) + 2)
    pieces: list[tuple[int, int, str, str]] = []
    ordered = sorted(symbols, key=lambda s: (int(s["line"]), -int(s["end_line"])))
    for symbol in ordered:
        start, end = max(1, int(symbol["line"])), min(len(lines), max(int(symbol["end_line"]), int(symbol["line"])))
        kind = symbol["kind"] or ""
        qualname = f"{symbol['container']}.{symbol['name']}" if symbol.get("container") else symbol["name"]
        if kind in FUNCTION_KINDS:
            for window_start, window_end in _windows(lines, start, end, MAX_CHUNK_LINES) or [(start, end)]:
                pieces.append((window_start, window_end, qualname, kind))
            for number in range(start, end + 1):
                covered[number] = True
        elif kind in CONTAINER_KINDS:
            members = [s for s in ordered if start < int(s["line"]) <= end and s is not symbol]
            header_end = min(end, start + CLASS_HEADER_LINES - 1)
            if members:
                header_end = min(header_end, int(members[0]["line"]) - 1)
            header_end = max(header_end, start)
            pieces.append((start, header_end, qualname, kind))
            for number in range(start, header_end + 1):
                covered[number] = True
    # module-level code and files without symbols: windows over the lines no symbol covers
    run_start = None
    for number in range(1, len(lines) + 2):
        free = number <= len(lines) and not covered[number]
        if free and run_start is None:
            run_start = number
        elif not free and run_start is not None:
            for window_start, window_end in _windows(lines, run_start, number - 1, WINDOW_LINES):
                pieces.append((window_start, window_end, "", "code"))
            run_start = None
    chunks = []
    for start, end, name, kind in sorted(pieces)[:MAX_CHUNKS_PER_FILE]:
        body = "\n".join(lines[start - 1:end])
        label = f"{kind} {name}".strip()
        chunks.append(Chunk(start, end, name, kind, f"{path}\n{label}\n{body}"[:MAX_CHUNK_CHARS]))
    return chunks


# --------------------------------------------------------------------------- #
# Storage
# --------------------------------------------------------------------------- #

def _pack(vector: list[float]) -> bytes:
    import numpy as np
    array = np.asarray(vector, dtype=np.float32)
    norm = float(np.linalg.norm(array))
    return (array / norm if norm > 0 else array).astype(np.float32).tobytes()


def _reset_if_model_changed(index: RepoIndex, model: str) -> None:
    with index.lock, atomic(index.conn):          # rolled back on any interruption (CRIT-4)
        if index._meta_raw("embed_model") not in (None, model):
            index.conn.execute("DELETE FROM chunks")
        index._set_meta("embed_model", model)


def pending_files(index: RepoIndex, model: str, limit: int | None = None) -> list[Any]:
    """Files whose chunks are missing or out of date (content hash / model), parsed files only."""
    sql = ("SELECT f.id, f.path, f.hash FROM files f WHERE f.error NOT IN ('too large', 'minified') AND NOT EXISTS "
           "(SELECT 1 FROM chunks c WHERE c.file_id = f.id AND c.file_hash = f.hash AND c.model = ?) ORDER BY f.path")
    if limit:
        sql += f" LIMIT {int(limit)}"
    return index.query(sql, (model,))


def coverage(index: RepoIndex, model: str) -> float:
    """Share of the parsed files whose chunks are up to date (1.0 for an empty project)."""
    total = index.query("SELECT COUNT(*) FROM files WHERE error NOT IN ('too large', 'minified')")[0][0]
    if not total:
        return 1.0
    done = index.query("SELECT COUNT(DISTINCT c.file_id) FROM chunks c JOIN files f ON f.id = c.file_id "
                       "AND f.hash = c.file_hash WHERE c.model = ?", (model,))[0][0]
    return done / total


def _symbols_of(index: RepoIndex, file_id: int) -> list[dict]:
    return [dict(r) for r in index.query("SELECT name, kind, line, end_line, container FROM symbols WHERE file_id = ?",
                                         (file_id,))]


def _read(root: Path, relative: str) -> str | None:
    path = root / relative
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            return None
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _chunks_of(index: RepoIndex, file_id: int, relative: str) -> list[Chunk]:
    """Chunks of one indexed file ([] when it cannot be read now)."""
    text = _read(index.root, relative)
    return chunk_file(relative, text, _symbols_of(index, file_id)) if text is not None else []


def _store(index: RepoIndex, file_id: int, digest: str, model: str, chunks: list[Chunk], vectors: list[list[float]]) -> None:
    with index.lock, atomic(index.conn):          # rolled back on any interruption (CRIT-4)
        current = index.conn.execute("SELECT hash FROM files WHERE id = ?", (file_id,)).fetchone()
        if current is None or current[0] != digest:
            return                                       # changed while it was embedded: done again later
        index.conn.execute("DELETE FROM chunks WHERE file_id = ?", (file_id,))
        if not chunks:
            index.conn.execute("INSERT INTO chunks(file_id, file_hash, model, start_line, end_line, name, kind, vector) "
                               "VALUES (?,?,?,0,0,'','empty',NULL)", (file_id, digest, model))
        else:
            index.conn.executemany(
                "INSERT INTO chunks(file_id, file_hash, model, start_line, end_line, name, kind, vector) VALUES (?,?,?,?,?,?,?,?)",
                [(file_id, digest, model, c.start, c.end, c.name, c.kind, _pack(v)) for c, v in zip(chunks, vectors)])


async def build(index: RepoIndex, embed: Embed, model: str, should_continue: Continue | None = None,
                max_files: int | None = None) -> dict:
    """
    Embeds the chunks of the pending files (per file: a stop leaves every finished file stored). should_continue is
    awaited before every batch; False stops the build. Returns statistics (files, chunks, complete).
    """
    # Every database access and the chunking run in worker threads: the index lock may be held by a sweep writing a
    # batch, and the event loop must never wait for it
    await asyncio.to_thread(_reset_if_model_changed, index, model)
    stats = {"files": 0, "chunks": 0, "complete": False, "stopped": False}
    pending = await asyncio.to_thread(pending_files, index, model, max_files)
    for row in pending:
        chunks = await asyncio.to_thread(_chunks_of, index, row["id"], row["path"])
        vectors: list[list[float]] = []
        for start in range(0, len(chunks), EMBED_BATCH):
            if should_continue is not None and not await should_continue():
                stats["stopped"] = True
                return stats
            batch = chunks[start:start + EMBED_BATCH]
            result = await embed([chunk.text for chunk in batch])
            if len(result) != len(batch):
                raise RuntimeError(f"the embedding model returned {len(result)} vectors for {len(batch)} texts")
            vectors += result
        await asyncio.to_thread(_store, index, row["id"], row["hash"], model, chunks, vectors)
        stats["files"] += 1
        stats["chunks"] += len(chunks)
    stats["complete"] = max_files is None or len(pending) < max_files
    index._semantic_matrix = None
    return stats


def _matrix(index: RepoIndex, model: str):
    """(rows, normalized float32 matrix) of the up-to-date chunks, cached until the chunks change."""
    import numpy as np
    key = tuple(index.query("SELECT COUNT(*), COALESCE(MAX(id), 0) FROM chunks WHERE model = ?", (model,))[0])
    cached = getattr(index, "_semantic_matrix", None)
    if cached is not None and cached[0] == (model, key):
        return cached[1], cached[2]
    rows = index.query("SELECT c.start_line, c.end_line, c.name, c.kind, c.vector, f.path FROM chunks c "
                       "JOIN files f ON f.id = c.file_id AND f.hash = c.file_hash "
                       "WHERE c.model = ? AND c.vector IS NOT NULL", (model,))
    meta = [(r["path"], r["start_line"], r["end_line"], r["name"], r["kind"]) for r in rows]
    if rows:
        dimension = len(rows[0]["vector"]) // 4
        usable = [i for i, r in enumerate(rows) if len(r["vector"]) == dimension * 4]
        meta = [meta[i] for i in usable]
        matrix = np.frombuffer(b"".join(rows[i]["vector"] for i in usable), dtype=np.float32).reshape(len(usable), dimension)
    else:
        matrix = np.zeros((0, 0), dtype=np.float32)
    index._semantic_matrix = ((model, key), meta, matrix)
    return meta, matrix


def search(index: RepoIndex, query_vector: list[float], model: str, limit: int = 20,
           under: str = "") -> list[ChunkHit]:
    """Chunks most similar to the query vector (cosine), best first; `under` limits them to a folder of the project."""
    import numpy as np
    meta, matrix = _matrix(index, model)
    if not meta:
        return []
    query = np.asarray(query_vector, dtype=np.float32)
    if query.shape[0] != matrix.shape[1]:
        return []
    norm = float(np.linalg.norm(query))
    scores = matrix @ (query / norm if norm > 0 else query)
    prefix = under.strip("/") + "/" if under.strip("/") not in ("", ".") else ""
    hits = []
    for position in np.argsort(-scores):
        path, start, end, name, kind = meta[int(position)]
        if prefix and not path.startswith(prefix):
            continue
        hits.append(ChunkHit(path, int(start), int(end), name, kind, float(scores[int(position)])))
        if len(hits) >= limit:
            break
    return hits


def rrf(*rankings: list, k: int = RRF_K) -> list[tuple[Any, float]]:
    """Reciprocal Rank Fusion of several ranked lists of keys: [(key, score)], best first."""
    scores: dict[Any, float] = {}
    for ranking in rankings:
        seen = set()
        for rank, key in enumerate(ranking):
            if key in seen:
                continue
            seen.add(key)
            scores[key] = scores.get(key, 0.0) + 1.0 / (k + rank + 1)
    return sorted(scores.items(), key=lambda item: -item[1])


def fuse_related(context, hits: list[ChunkHit], limit: int = 40):
    """
    find_related for a question: the graph results (in their ranked order) and the semantic hits fused by RRF.
    A semantic hit inside an item already listed reinforces it; the others are added as "semantic" items.
    """
    from engine.coding.repo_index.retrieval import RelatedItem

    items = list(context.items)
    graph = [("item", position) for position in range(len(items))]
    semantic_keys = []
    for hit in hits:
        match = next((position for position, item in enumerate(items) if item.path == hit.path and (
            not item.line or hit.start <= item.line <= hit.end)), None)
        if match is not None:
            semantic_keys.append(("item", match))
        else:
            label = hit.name or f"lines {hit.start}-{hit.end}"
            items.append(RelatedItem("semantic", hit.path, hit.start, label,
                                     f"lines {hit.start}-{hit.end}, similarity {hit.score:.2f}", 0.0))
            semantic_keys.append(("item", len(items) - 1))
    fused = rrf(graph, semantic_keys)
    for (_, position), score in fused:
        items[position].score = round(score * 1000, 3)
    context.items = [items[position] for (_, position), _ in fused][:limit]
    return context


# --------------------------------------------------------------------------- #
# Turn glue: settings, residency, background build, query
# --------------------------------------------------------------------------- #

_tasks: dict[str, asyncio.Task] = {}
_retry_at: dict[str, float] = {}
_warned: set[str] = set()


def _settings(services: SettingsView | None):
    return getattr(services, "settings", None)


def enabled(services: SettingsView | None) -> bool:
    settings = _settings(services)
    agent = getattr(settings, "agent", None)
    mode = str(getattr(agent, "semantic_code_search", "auto") or "auto").lower()
    return mode not in ("off", "false", "0", "no") and bool(embedding_model(services))


def embedding_model(services: SettingsView | None) -> str:
    memory = getattr(_settings(services), "memory", None)
    return str(getattr(memory, "embedding_model", "") or "")


async def _fits(services: ModelAccess, model: str) -> bool:
    residency = getattr(services, "residency", None)
    if residency is None:
        return True
    try:
        return bool(await residency.fits_alongside(model))
    except Exception as exc:
        logger.debug("Residency check failed: %s", exc)
        return False


def _turn_active(services: ModelAccess) -> bool:
    residency = getattr(services, "residency", None)
    return bool(residency is not None and getattr(residency, "turn_active", False))


def _embedder(services: ModelAccess, model: str) -> Embed:
    async def embed(texts: list[str]) -> list[list[float]]:
        return await services.ollama.embed(model, texts)
    return embed


def schedule(services: ModelAccess | None, root: Path | str | None) -> bool:
    """Starts the background build of the semantic index of root (no-op when off / running / cooling down)."""
    if root is None or services is None or not enabled(services):
        return False
    from engine.coding import repo_index
    index = repo_index.existing_index(root)
    if index is None:
        return False                                     # the graph index comes first (its symbols give the chunks)
    key = str(index.root)
    task = _tasks.get(key)
    if task is not None and not task.done():
        return False
    if time.monotonic() < _retry_at.get(key, 0.0):
        return False
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return False
    _tasks[key] = loop.create_task(_background(services, index, embedding_model(services)))
    return True


async def _background(services: ModelAccess, index: RepoIndex, model: str) -> None:
    key = str(index.root)
    started = time.monotonic()

    async def should_continue() -> bool:
        return not _turn_active(services) and await _fits(services, model)

    try:
        while time.monotonic() - started < MAX_BACKGROUND_S:
            while _turn_active(services):                 # in the background only: between turns
                await asyncio.sleep(IDLE_POLL_S)
            if not await _fits(services, model):
                logger.info("Semantic code index of %s postponed: %s would evict the loaded model", index.root, model)
                _retry_at[key] = time.monotonic() + RETRY_AFTER_S
                return
            stats = await build(index, _embedder(services, model), model, should_continue, max_files=50)
            if stats["complete"] and not stats["stopped"]:
                logger.info("Semantic code index of %s up to date (%.0f%% of the files)", index.root,
                            100 * await asyncio.to_thread(coverage, index, model))
                return
            if stats["stopped"] and not _turn_active(services):
                _retry_at[key] = time.monotonic() + RETRY_AFTER_S
                return                                   # stopped by the residency policy
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        _retry_at[key] = time.monotonic() + FAILURE_COOLDOWN_S
        if model not in _warned:
            _warned.add(model)
            logger.warning("Semantic code index not built (embedding model %s: %s). Install the model with "
                           "`ollama pull %s` or set agent.semantic_code_search: off; text search is used meanwhile.",
                           model, exc, model)
        else:
            logger.debug("Semantic code index build failed: %s", exc)


async def query(services: ModelAccess | None, root: Path | str | None, text: str, limit: int = 20, under: str = "") -> list[ChunkHit] | None:
    """
    Semantic hits for a natural-language query, or None when the semantic search is not usable now (off, index not
    built enough, embedding model missing or it would evict the loaded model): the caller degrades to text search.
    """
    if root is None or services is None or not enabled(services) or not text.strip():
        return None
    from engine.coding import repo_index
    index = repo_index.existing_index(root)
    if index is None:
        return None
    model = embedding_model(services)
    try:
        if await asyncio.to_thread(coverage, index, model) < MIN_COVERAGE:
            return None
        if not await _fits(services, model):
            return None
        vectors = await services.ollama.embed(model, [embedding_prompts.query_text(model, text.strip()[:2000],
                                                                                embedding_prompts.CODE)])
        if not vectors:
            return None
        return await asyncio.to_thread(search, index, vectors[0], model, limit, under)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.info("Semantic code search not available: %s", exc)
        return None


NATURAL_WORD = re.compile(r"[A-Za-zÀ-ɏ]{2,}")
REGEX_SYNTAX = re.compile(r"[\\^$*+?()\[\]{}|]")


def looks_natural(pattern: str) -> bool:
    """A natural-language query ('where are the prices rounded') rather than a regex or an identifier."""
    text = (pattern or "").strip()
    if REGEX_SYNTAX.search(text) or "_" in text or "." in text.replace("...", ""):
        return False
    words = NATURAL_WORD.findall(text)
    return len(words) >= 3 and len(words) >= len(text.split()) * 0.75


__all__ = ["Chunk", "ChunkHit", "build", "chunk_file", "coverage", "enabled", "fuse_related", "looks_natural",
           "pending_files", "query", "rrf", "schedule", "search"]

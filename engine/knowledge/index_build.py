"""
Incremental indexing of the knowledge index: the walk of a source, OCR, loading, chunking with contextual headers,
embeddings (shared between identical files), the one-time redaction pass and the upgrade of outdated files (a
mixin of KnowledgeIndex).
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

import numpy as np

from engine.core.i18n import localization_fields, msg
from engine.core.ids import new_id, utc_now_iso
from engine.core.platform.processes import ProcessScope
from engine.knowledge.loaders.documents import LoadedDocument, Section, is_supported_document, load_document_full
from engine.coding.analysis.code_map import SOURCE_SUFFIXES
from engine.coding.verification.security.secret_scan import redact_secrets
from engine.knowledge.ocr import OCR_MISSING, OCR_PENDING, DocumentOcr, is_image, missing_programs, renders_pages
from engine.knowledge.text_chunker import chunk_code, chunk_sections, contextual_header
from engine.tools.files.files import is_sensitive_in_folder
from engine.knowledge.index_model import (
    Candidates, EMBED_BATCH, INDEX_VERSION, MAX_FILES_PER_SOURCE, MAX_FILE_BYTES, ProgressCallback, REDACTION_BATCH,
    REDACTION_META_KEY, REPORT_SKIPPED_SENSITIVE, REPORT_TOO_LARGE, REPORT_UNSUPPORTED, SKIPPED_DIRECTORIES,
    SOURCE_CONNECTOR, SOURCE_MAIL, STATUS_INDEXING, STATUS_READY, _redacted_rows, _to_blob, classify_import_error,
    file_hash, import_status, logger
)


class IndexingMixin:
    """Incremental indexing of the sources' files."""

    # ------------------------------------------------------------------ #
    # Incremental indexing
    # ------------------------------------------------------------------ #

    def _indexes_images(self) -> bool:
        return self.options.ocr != "off" and bool(self.options.ocr_images)

    def _candidate_files(self, folder: Path) -> Candidates:
        """The files of the folder: the ones to index, the ones skipped (secrets, size) and the unsupported extensions."""
        found = Candidates()
        images = self._indexes_images()
        for root, directories, names in os.walk(folder):
            root_path = Path(root)
            directories[:] = [d for d in directories if d not in SKIPPED_DIRECTORIES and not d.startswith(".")
                              and not self._is_excluded(root_path / d)]
            for name in names:
                path = root_path / name
                if name.startswith("."):
                    continue
                if not (is_supported_document(path) or (images and is_image(path))):
                    if path.suffix:
                        found.unsupported[path.suffix.lower()] += 1
                    continue
                if is_sensitive_in_folder(path, folder):
                    found.skipped.append((path, REPORT_SKIPPED_SENSITIVE, "name of a file that may hold secrets"))
                    continue
                try:
                    size = path.stat().st_size
                except OSError:
                    continue
                if size > MAX_FILE_BYTES:
                    found.skipped.append((path, REPORT_TOO_LARGE, f"{size // (1024 * 1024)} MB, limit {MAX_FILE_BYTES // (1024 * 1024)} MB"))
                    continue
                found.files.append(path)
                if len(found.files) >= MAX_FILES_PER_SOURCE:
                    return found
        return found

    def _is_excluded(self, directory: Path) -> bool:
        """A folder inside one of the excluded folders (resolved once: symbolic links count where they point)."""
        if not self._excluded:
            return False
        resolved = directory.resolve()
        return any(resolved == excluded or resolved.is_relative_to(excluded) for excluded in self._excluded)

    def _new_ocr(self) -> DocumentOcr:
        return DocumentOcr(self.options.ocr, self.vision, self.residency, self.options.ocr_vision_pages_per_run,
                           granite=bool(getattr(self.options, "granite_docling", False)))

    async def _needs_work(self, path: Path, info: dict | None, ocr: DocumentOcr) -> bool:
        try:
            mtime = path.stat().st_mtime
        except OSError:
            return True                                # gone since the walk: _index_file reports it, the run goes on
        if info is None or info["mtime"] != mtime:
            return True
        if int(info.get("index_version") or 1) < INDEX_VERSION:
            return True                                # older format: re-embedded (migration)
        status = info.get("ocr_status")
        if status == OCR_PENDING:
            return True
        if status == OCR_MISSING and ocr.enabled:
            return (await ocr.engine()).name is not None   # an OCR engine appeared since: read it now
        return False

    async def index_source(self, source_id: str, on_progress: ProgressCallback = None,
                           background: bool = False) -> dict[str, int]:
        """
        Indexes (or updates) a folder. It processes only the new or modified files and the files of an older
        index format. background: the run stops as soon as a chat turn starts (the next run continues: resumable).
        """
        lock = self._locks.setdefault(source_id, asyncio.Lock())
        async with lock:
            self._ensure_schema()
            source = self.get_source(source_id)
            if not source:
                return {}
            folder = Path(source["path"])
            if source.get("kind") == SOURCE_CONNECTOR:
                self._ensure_mirror(source)            # a mirror deleted by hand is filled again by the sync
            if not await asyncio.to_thread(folder.is_dir):
                # Unmounted drive, network share offline, folder renamed: an empty walk would drop every indexed file
                # of the source (and re-embed them all when it comes back). The index stays as it is, with a notice.
                logger.info("Indexing of %s skipped: the folder is not reachable", folder)
                template = "Folder not found: {folder}"
                notice = json.dumps({"text": msg(template, folder=str(folder)), "key": template,
                                     "params": {"folder": str(folder)}}, ensure_ascii=False)
                self._set_status(source_id, STATUS_READY, notice=notice)
                return {"files": int(source.get("file_count") or 0), "chunks": int(source.get("chunk_count") or 0),
                        "updated": 0, "removed": 0, "skipped_sensitive": 0, "missing": True,
                        "report": self._report_summary(source_id)}
            self._set_status(source_id, STATUS_INDEXING)
            # Remote sources first bring their mirror up to date (a failure: a notice, the index kept as it is)
            kind = source.get("kind")
            mail_notice = (await self._sync_mail(source) if kind == SOURCE_MAIL
                           else await self._sync_connector(source) if kind == SOURCE_CONNECTOR else None)
            # Sensitive files are not candidates: already indexed ones are removed below like deleted files
            candidates = await asyncio.to_thread(self._candidate_files, folder)
            files = candidates.files
            skipped_sensitive = sum(1 for _, status, _ in candidates.skipped if status == REPORT_SKIPPED_SENSITIVE)
            known = {row["path"]: dict(row) for row in self._db.query("SELECT * FROM knowledge_files WHERE source_id = ?", (source_id,))}
            current_paths = {str(p) for p in files}
            removed = [info for path, info in known.items() if path not in current_paths]
            ocr = self._new_ocr()
            changed = [p for p in files if await self._needs_work(p, known.get(str(p)), ocr)]

            for info in removed:
                self._delete_file(info["id"])
            reports: dict[str, tuple[str, str]] = {}        # path -> (status, detail) of this run
            done = 0
            for number, path in enumerate(changed, 1):
                if background and self.residency is not None and getattr(self.residency, "turn_active", False):
                    logger.info("Indexing of %s paused: a chat turn started (%d files left)", folder, len(changed) - done)
                    break
                if on_progress and (number == 1 or number % 25 == 0):
                    await on_progress(msg("Indexing {folder}: {done}/{total} files",
                                          folder=folder.name, done=number, total=len(changed)))
                try:
                    reports[str(path)] = await self._index_file(source_id, path, known.get(str(path)), ocr)
                except Exception as exc:
                    reports[str(path)] = classify_import_error(exc)
                    logger.info("File not indexed %s: %s", path, exc)
                done += 1
            for path, status, detail in candidates.skipped:
                reports[str(path)] = (status, detail)
            for extension, count in candidates.unsupported.items():
                reports[f"*{extension}"] = (REPORT_UNSUPPORTED, str(count))
            self._write_reports(source_id, reports, current_paths)

            stats = self._db.query(
                "SELECT COUNT(DISTINCT f.id) AS files, COUNT(c.id) AS chunks FROM knowledge_files f "
                "LEFT JOIN knowledge_chunks c ON c.file_id = f.id WHERE f.source_id = ?", (source_id,))[0]
            self._set_status(source_id, STATUS_READY, file_count=stats["files"], chunk_count=stats["chunks"],
                             last_indexed_at=utc_now_iso(), notice=mail_notice or self._ocr_notice(source_id))
            self._drop_matrix(source["user_id"])
            if skipped_sensitive:
                logger.info("Indexing of %s: %d files that may hold secrets skipped", folder, skipped_sensitive)
            return {"files": stats["files"], "chunks": stats["chunks"], "updated": done, "removed": len(removed),
                    "skipped_sensitive": skipped_sensitive, "report": self._report_summary(source_id)}

    def _ocr_notice(self, source_id: str) -> str | None:
        """JSON notice for the Documents panel when files wait for an OCR engine (how to install it)."""
        rows = self._db.query("SELECT path, ocr_status FROM knowledge_files WHERE source_id = ? AND ocr_status IN (?, ?)",
                              (source_id, OCR_MISSING, OCR_PENDING))
        missing = [r for r in rows if r["ocr_status"] == OCR_MISSING]
        if missing:
            programs = missing_programs(any(r["path"].lower().endswith(".pdf") for r in missing))
            if programs:
                text = msg("{count} scanned documents or images have no text: install {program} to read them ({command})",
                           count=len(missing), program=" + ".join(p for p, _ in programs),
                           command="; ".join(c for _, c in programs))
            else:
                text = msg("{count} scanned documents or images have no text: OCR is disabled in the settings",
                           count=len(missing))
        elif rows:
            text = msg("{count} scanned documents wait for OCR: they will be read at the next update", count=len(rows))
        else:
            return None
        return json.dumps({"text": str(text), **localization_fields(text)}, ensure_ascii=False)

    async def redact_stored_once(self) -> int:
        """
        Once per database: removes the indexed files that are now sensitive and redacts the secrets of the chunks stored
        before redaction existed, in place (text and full-text index; the embeddings are kept: no re-embedding).
        The database is used from the event loop only; the checks of the paths and the scan of the texts (the slow
        part) run in a thread, batch by batch, so a shutdown never closes the connection under a worker thread.
        Returns the number of chunks changed or removed.
        """
        if self._db.query("SELECT 1 FROM meta WHERE key = ?", (REDACTION_META_KEY,)):
            return 0
        changed = 0
        sources = {row["id"]: Path(row["path"]) for row in self._db.query("SELECT id, path FROM knowledge_sources")}
        files = [(row["id"], Path(row["path"]), sources.get(row["source_id"]))
                 for row in self._db.query("SELECT id, source_id, path FROM knowledge_files")]
        sensitive = await asyncio.to_thread(lambda: [file_id for file_id, path, folder in files
                                                     if folder is not None and is_sensitive_in_folder(path, folder)])
        for file_id in sensitive:
            changed += self._db.query("SELECT COUNT(*) AS n FROM knowledge_chunks WHERE file_id = ?", (file_id,))[0]["n"]
            self._delete_file(file_id)
        updates, last_rowid = [], 0
        while True:
            rows = [tuple(row) for row in self._db.query(
                "SELECT rowid, header, text FROM knowledge_chunks WHERE rowid > ? ORDER BY rowid LIMIT ?",
                (last_rowid, REDACTION_BATCH))]
            if not rows:
                break
            last_rowid = rows[-1][0]
            updates += await asyncio.to_thread(_redacted_rows, rows)
        with self._db.transaction() as conn:
            fts = bool(conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'knowledge_chunks_fts'").fetchone())
            header_column = fts and "header" in {r[1] for r in conn.execute("PRAGMA table_info(knowledge_chunks_fts)")}
            for rowid, header, old, new in updates:
                if header_column:
                    conn.execute("INSERT INTO knowledge_chunks_fts(knowledge_chunks_fts, rowid, header, text) "
                                 "VALUES ('delete', ?, ?, ?)", (rowid, header, old))
                    conn.execute("INSERT INTO knowledge_chunks_fts(rowid, header, text) VALUES (?, ?, ?)", (rowid, header, new))
                elif fts:
                    conn.execute("INSERT INTO knowledge_chunks_fts(knowledge_chunks_fts, rowid, text) VALUES ('delete', ?, ?)",
                                 (rowid, old))
                    conn.execute("INSERT INTO knowledge_chunks_fts(rowid, text) VALUES (?, ?)", (rowid, new))
                conn.execute("UPDATE knowledge_chunks SET text = ? WHERE rowid = ?", (new, rowid))
            conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, '1')", (REDACTION_META_KEY,))
        changed += len(updates)
        if changed:
            self.invalidate_cache()
            logger.info("Document index: %d stored chunks redacted or removed (secrets, sensitive files)", changed)
        return changed

    async def upgrade_outdated(self, on_progress: ProgressCallback = None) -> int:
        """Background migration: re-embeds the files indexed by an older INDEX_VERSION (stops when a turn starts)."""
        self._ensure_schema()
        try:
            await self.redact_stored_once()
        except Exception as exc:                      # a cleanup: the next run retries it
            logger.warning("Stored document chunks not redacted: %s", exc)
        rows = self._db.query("SELECT DISTINCT source_id FROM knowledge_files WHERE index_version < ?", (INDEX_VERSION,))
        upgraded = 0
        for row in rows:
            if self.residency is not None and getattr(self.residency, "turn_active", False):
                break
            result = await self.index_source(row["source_id"], on_progress, background=True)
            upgraded += int(result.get("updated") or 0)
        return upgraded

    def _delete_file(self, file_id: str) -> None:
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM knowledge_chunks WHERE file_id = ?", (file_id,))
            conn.execute("DELETE FROM knowledge_files WHERE id = ?", (file_id,))

    async def _load(self, path: Path, ocr: DocumentOcr) -> tuple[LoadedDocument, str | None]:
        """Text of the file, with OCR for scanned PDF pages and images; (document, OCR status or None)."""
        with ProcessScope():      # a cancelled indexing reaches the thread: its programs end, no further page is read
            document = await asyncio.to_thread(load_document_full, path)
        image = is_image(path)
        pages = document.pages_without_text
        if pages and len(pages) < len(document.sections):
            pages = []                 # mostly text: the empty pages are blank pages or figures, not a scan
        if pages and not renders_pages(path):
            pages = []                 # DjVu, XPS: listed pages without text, but no page images for an OCR engine
        pages = pages[: max(1, int(self.options.ocr_max_pages))]
        if not (image or pages) or not ocr.enabled:
            return document, (OCR_MISSING if image or pages else None)
        texts, status = await ocr.read(path, pages if not image else None)
        if image:
            document.sections = [Section(text, "image (OCR)") for text in texts.values()]
        elif texts:
            ocr_sections = [Section(text, f"page {page} (OCR)") for page, text in texts.items()]
            number = lambda s: int(s.location.split()[1]) if s.location.startswith("page ") else 0   # noqa: E731
            document.sections = sorted(document.sections + ocr_sections, key=number)
        return document, status

    def _chunk_header(self, document: LoadedDocument, path: Path, location: str) -> str:
        if not self.options.contextual_headers:
            return path.name
        return contextual_header(document.title or path.name, location, document.date)

    async def _index_file(self, source_id: str, path: Path, previous: dict | None, ocr: DocumentOcr | None = None) -> tuple[str, str]:
        """Reads, chunks, embeds and stores one file; (report status, detail) for the import report."""
        document, ocr_status = await self._load(path, ocr or self._new_ocr())
        # Secrets (keys, passwords) replaced by a placeholder before chunking: a key block is never split from its marks
        document.sections = [Section(redact_secrets(section.text)[0], section.location) for section in document.sections]
        # Source code: chunks per function/class (units of meaning); other documents: by paragraphs
        code_text = path.read_text(encoding="utf-8", errors="replace") if path.suffix.lower() in SOURCE_SUFFIXES else ""
        code_text = redact_secrets(code_text)[0] if code_text else ""
        chunks = (await asyncio.to_thread(chunk_code, path, code_text) if code_text else []) or chunk_sections(document.sections)
        headers = [self._chunk_header(document, path, chunk.location) for chunk in chunks]
        content_hash = await asyncio.to_thread(file_hash, path)
        # The previous version of this file counts as a twin too: a file whose modification time changed but whose
        # content did not (touched, checked out again, copied back by a sync tool) keeps its vectors
        vectors = await self._embed_chunks(headers, chunks, content_hash, "")
        if previous:
            self._delete_file(previous["id"])
        file_id = new_id()
        stat = path.stat()
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO knowledge_files (id, source_id, path, mtime, size, indexed_at, index_version, ocr_status, "
                         "title, content_hash, extractor, quality, author, doc_date) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (file_id, source_id, str(path), stat.st_mtime, stat.st_size, utc_now_iso(), INDEX_VERSION,
                          ocr_status, document.title, content_hash, document.extractor, document.quality, document.author,
                          document.date))
            conn.executemany(
                "INSERT INTO knowledge_chunks (id, file_id, source_id, chunk_index, text, location, embedding, header) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [(new_id(), file_id, source_id, index, chunk.text, chunk.location, _to_blob(vector), header)
                 for index, (chunk, vector, header) in enumerate(zip(chunks, vectors, headers))],
            )
        return import_status(document, ocr_status, len(chunks))

    def _twin_embeddings(self, content_hash: str, exclude_file_id: str) -> dict[tuple[str, str], list[float]]:
        """Embeddings already computed for a file with the same content (another folder): (header, text) -> vector."""
        rows = self._db.query(
            """SELECT c.header, c.text, c.embedding FROM knowledge_chunks c JOIN knowledge_files f ON f.id = c.file_id
               WHERE f.content_hash = ? AND f.index_version = ? AND f.id != ? AND c.embedding IS NOT NULL""",
            (content_hash, INDEX_VERSION, exclude_file_id))
        return {(row["header"] or "", row["text"]): np.frombuffer(row["embedding"], dtype=np.float32).tolist() for row in rows}

    async def _embed_chunks(self, headers: list[str], chunks: list, content_hash: str, exclude_file_id: str) -> list[list[float]]:
        """Vectors of the chunks: reused from an identical file when its chunks match, embedded otherwise (in batches)."""
        known = self._twin_embeddings(content_hash, exclude_file_id) if chunks else {}
        vectors: list = [known.get((header, chunk.text)) for header, chunk in zip(headers, chunks)]
        missing = [index for index, vector in enumerate(vectors) if vector is None]
        for start in range(0, len(missing), EMBED_BATCH):
            batch = missing[start:start + EMBED_BATCH]
            embedded = await self._client.embed(self._model, [f"{self._document_prefix}{headers[i]}\n{chunks[i].text}"
                                                              for i in batch])
            for index, vector in zip(batch, embedded):
                vectors[index] = vector
        return vectors

    def _neighbour_texts(self, file_id: str, chunk_index: int, radius: int) -> tuple[str, str]:
        """Text of the chunks before and after one chunk of a document (joined when the radius is wider than 1)."""
        rows = self._db.query(
            "SELECT chunk_index, text FROM knowledge_chunks WHERE file_id = ? AND chunk_index BETWEEN ? AND ? "
            "AND chunk_index != ? ORDER BY chunk_index", (file_id, chunk_index - radius, chunk_index + radius, chunk_index))
        before = "\n".join(row["text"] for row in rows if row["chunk_index"] < chunk_index)
        after = "\n".join(row["text"] for row in rows if row["chunk_index"] > chunk_index)
        return before, after

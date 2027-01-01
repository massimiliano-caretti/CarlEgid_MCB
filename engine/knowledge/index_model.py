"""
The shared names of the knowledge index (engine/knowledge/knowledge_index.py): limits and versions, source and
import-report statuses, SearchHit and Candidates, and the small helpers (error classification, file hash, search
filters, vector blobs, redaction of stored chunks).
"""

from __future__ import annotations

import hashlib
import logging
from array import array
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Awaitable, Callable

from engine.core.i18n import mark
from engine.knowledge.loaders.documents import QUALITY_SPARSE, LoadedDocument
from engine.coding.verification.security.secret_scan import redact_secrets
from engine.knowledge.ocr import OCR_MISSING, OCR_PENDING


logger = logging.getLogger("engine.knowledge.knowledge_index")     # one log name for the index and its mixins

SKIPPED_DIRECTORIES = {
    ".git", ".svn", ".hg", "node_modules", "__pycache__", ".venv", "venv", "env", ".env", "site-packages",
    ".cache", ".mypy_cache", ".pytest_cache", ".ipynb_checkpoints", "dist", "build", ".idea", ".vscode",
    ".tox", "wandb", "mlruns", "lightning_logs", "checkpoints",
}
MAX_FILE_BYTES = 15 * 1024 * 1024
MAX_FILES_PER_SOURCE = 20000
EMBED_BATCH = 32
# Version of the format of the indexed chunks. Files indexed by an older version are re-embedded incrementally.
#   1  chunk text with the file name in front of the embedding
#   2  contextual header (title, section path, date) embedded and indexed for full-text search; OCR
INDEX_VERSION = 2
# One-time pass over the chunks stored before secrets were redacted and sensitive files skipped (no re-embedding)
REDACTION_META_KEY = "knowledge_redaction_v1"
REDACTION_BATCH = 2000                        # chunks read per step of that pass (the scan of each batch runs in a thread)
# Candidates of each separate ranking (dense, sparse) before the fusion
DENSE_CANDIDATES = 40
SPARSE_CANDIDATES = 40
# Prefixes recommended by nomic-embed-text; other models (e.g. bge-m3) do not need them
NOMIC_DOCUMENT_PREFIX = "search_document: "
NOMIC_QUERY_PREFIX = "search_query: "
# Status of a source: saved in the database and shown by the interface, which translates it.
# Rows written by older versions may still hold "in attesa", "indicizzazione", "pronto" until the next indexing.
SOURCE_FOLDER, SOURCE_MAIL = "folder", "mail"     # knowledge_sources.kind
# The pages asked about through the browser extension (opt-in, engine/integrations/browsing_memory.py)
SOURCE_BROWSING = "browsing"
# A document connector mirrored into the data directory (OneDrive, SharePoint, Google Drive, Confluence: PC-4.5,
# engine/knowledge/connector_source.py)
SOURCE_CONNECTOR = "connector"
# Chunks copied from a vector store (FEAT-22, vector_stores/local_store.py): no folder to walk, never synced
SOURCE_STORE = "store"
STATUS_WAITING = mark("waiting")
STATUS_INDEXING = mark("indexing")
STATUS_READY = mark("ready")

ProgressCallback = Callable[[str], Awaitable[None]] | None


@dataclass
class SearchHit:
    text: str
    path: str
    location: str
    score: float
    header: str = ""
    chunk_id: str = ""
    before: str = ""              # text of the previous chunk of the same document (search(neighbours=...))
    after: str = ""               # text of the next one
    date: str = ""                # document date (YYYY-MM-DD) and author, from the metadata
    author: str = ""
    title: str = ""               # document title (metadata or file name): versions of a document share it
    whole: bool = False           # the whole document, not an excerpt (a collection's whole small documents, FEAT-6)

    def citation(self) -> str:
        return f"{self.path} ({self.location})"


# What a walk of a folder saw (CRIT-12): only a COMPLETE scan may remove a document from the index
SCAN_COMPLETE = "complete"            # every folder listed, no limit reached
SCAN_PARTIAL = "partial"              # stopped at the file limit (MAX_FILES_PER_SOURCE)
SCAN_INTERRUPTED = "interrupted"      # stopped by a chat turn (background run)
SCAN_UNREACHABLE = "unreachable"      # the folder, or one of its sub-folders, could not be listed


@dataclass
class Candidates:
    """What the walk of a folder found: files to index, files skipped with the reason, unsupported extensions, and
    how far the walk went (scan: one of SCAN_*)."""
    files: list[Path] = field(default_factory=list)
    skipped: list[tuple[Path, str, str]] = field(default_factory=list)     # (path, report status, detail)
    unsupported: Counter = field(default_factory=Counter)                 # extension -> number of files
    scan: str = SCAN_COMPLETE


@dataclass(frozen=True)
class Fingerprint:
    """A file's identity at one moment (CRIT-10): read before and after the text, equal = a stable version was read."""
    size: int
    mtime_ns: int
    mtime: float                      # the float stored in knowledge_files.mtime (what _needs_work compares)
    content_hash: str


def fingerprint(path: Path) -> Fingerprint:
    """Size, modification time and SHA-256 of the file now (OSError when it is gone)."""
    stat = path.stat()
    return Fingerprint(stat.st_size, stat.st_mtime_ns, stat.st_mtime, file_hash(path))


# Per-file import report (Documents panel): what the indexer did with each file of a folder and why
REPORT_INDEXED, REPORT_PARTIAL, REPORT_NEEDS_OCR, REPORT_EMPTY = "indexed", "partial", "needs_ocr", "empty"
REPORT_SKIPPED_SENSITIVE, REPORT_TOO_LARGE, REPORT_UNSUPPORTED = "skipped_sensitive", "too_large", "unsupported"
REPORT_CORRUPT, REPORT_PASSWORD, REPORT_FAILED = "corrupt", "password_protected", "failed"
REPORT_STATUSES = (REPORT_INDEXED, REPORT_PARTIAL, REPORT_NEEDS_OCR, REPORT_EMPTY, REPORT_SKIPPED_SENSITIVE,
                   REPORT_TOO_LARGE, REPORT_UNSUPPORTED, REPORT_CORRUPT, REPORT_PASSWORD, REPORT_FAILED)
HASH_BLOCK = 1024 * 1024


def classify_import_error(exc: BaseException) -> tuple[str, str]:
    """(report status, detail) of a failure while reading a file: password-protected, corrupt or other."""
    detail = f"{type(exc).__name__}: {exc}".strip()[:200]
    lowered = detail.lower()
    if any(word in lowered for word in ("decrypt", "password", "encrypted")):
        return REPORT_PASSWORD, detail
    if any(word in lowered for word in ("badzipfile", "not a zip", "corrupt", "eof marker", "pdfreaderror", "pdfstreamerror",
                                        "stream has ended", "invalid pdf header", "emptyfile", "parseerror",
                                        "not well-formed", "truncated", "invalid")):
        return REPORT_CORRUPT, detail
    return REPORT_FAILED, detail


def import_status(document: LoadedDocument, ocr_status: str | None, chunks: int) -> tuple[str, str]:
    """(report status, detail) of a file that was read: indexed, partial (poor text layer, OCR pending, scanned pages
    left unread), empty..."""
    unread = f"{len(document.pages_unread)} scanned or image-only pages not read" if document.pages_unread else ""
    if not chunks:
        if ocr_status == OCR_MISSING:
            return REPORT_NEEDS_OCR, f"{len(document.pages_without_text) or 1} scanned pages or images without text"
        if ocr_status == OCR_PENDING:
            return REPORT_PARTIAL, "OCR pending: read at the next run"
        if unread:
            return REPORT_PARTIAL, f"no text found; {unread}"
        return REPORT_EMPTY, f"no text found ({document.extractor or 'no extractor'})"
    detail = f"{chunks} chunks ({document.extractor})"
    if ocr_status == OCR_PENDING:
        return REPORT_PARTIAL, f"{detail}; OCR pending for {len(document.pages_unread)} pages"
    if ocr_status == OCR_MISSING:
        return REPORT_PARTIAL, f"{detail}; {len(document.pages_without_text)} scanned pages need an OCR engine"
    if unread:
        return REPORT_PARTIAL, f"{detail}; {unread}"
    if document.quality == QUALITY_SPARSE:
        return REPORT_PARTIAL, f"{detail}; poor text layer"
    return REPORT_INDEXED, detail


def file_hash(path: Path) -> str:
    """SHA-256 of the file content: identical files in two folders share their embeddings."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(HASH_BLOCK), b""):
            digest.update(block)
    return digest.hexdigest()


def passes_filters(row: dict, filters: dict) -> bool:
    """A chunk's document against the search filters: date range (document date), file types, name, author."""
    path = str(row.get("path") or "")
    if filters.get("types") and Path(path).suffix.lower() not in filters["types"]:
        return False
    if filters.get("name") and str(filters["name"]).lower() not in path.lower():
        return False
    if filters.get("author") and str(filters["author"]).lower() not in str(row.get("author") or "").lower():
        return False
    date = str(row.get("doc_date") or "")
    if filters.get("date_from") and (not date or date < str(filters["date_from"])):
        return False
    if filters.get("date_to") and (not date or date > str(filters["date_to"])):
        return False
    return True


def _to_blob(vector: list[float]) -> bytes:
    return array("f", vector).tobytes()


def _redacted_rows(rows: list[tuple]) -> list[tuple]:
    """(rowid, header, old text, redacted text) of the chunks that contain secrets: CPU work only, no database."""
    redacted_rows = []
    for rowid, header, text in rows:
        redacted, count = redact_secrets(text or "")
        if count:
            redacted_rows.append((rowid, header, text, redacted))
    return redacted_rows

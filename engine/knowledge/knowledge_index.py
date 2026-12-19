"""
Knowledge index: the user's folders made searchable.

The user points to some folders (e.g. ~/PYTHON CODE, ~/Documents). The index:
  1. walks them (skipping technical folders: .git, node_modules, virtual environments... and files that may hold
     secrets: is_sensitive_path's names, e.g. id_rsa, *.pem, credentials.json)
  2. extracts the text of the supported files (OCR for scanned PDF pages and images: ocr.py), redacts the secrets it
     contains (keys, passwords: secret_scan.redact_secrets) and splits it into chunks, each with a contextual header
     (document title, section path, date)
  3. computes the embeddings (the configured embedding model on Ollama) and saves them in SQLite
  4. updates itself incrementally: it reprocesses only the new or modified files, and the files indexed by an
     older version of the index format (INDEX_VERSION: re-embedded in the background, resumable)

The search is truly hybrid: dense (embeddings, numpy) and sparse (FTS5 BM25) candidates are retrieved
SEPARATELY and fused with Reciprocal Rank Fusion (retrieval.py), so an exact code, name or ID found only by the
full-text index is not lost; complex questions are decomposed into sub-questions merged the same way; the
fused top candidates can be reordered by a cross-encoder (reranker.py). Sources are cited with the file path and
position (page, lines, slide). Sources can be grouped in collections ("Home", "Work", "Papers"...) that a chat
selects.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from pathlib import Path

import numpy as np

from engine.core.settings import KnowledgeSettings
from engine.knowledge.evidence import EvidenceRegistry
from engine.llm.backends import embedding_prompts
from engine.llm.backends.ollama_client import OllamaClient
from engine.storage.database import Database
from engine.storage.migrations import Step, add_columns
from engine.knowledge.index_build import IndexingMixin
from engine.knowledge.index_collections import CollectionsMixin
from engine.knowledge.index_model import (  # noqa: F401 - re-exported: the index's names stay importable here
    Candidates, DENSE_CANDIDATES, EMBED_BATCH, HASH_BLOCK, INDEX_VERSION, MAX_FILES_PER_SOURCE, MAX_FILE_BYTES,
    NOMIC_DOCUMENT_PREFIX, NOMIC_QUERY_PREFIX, ProgressCallback, REDACTION_BATCH, REDACTION_META_KEY,
    REPORT_CORRUPT, REPORT_EMPTY, REPORT_FAILED, REPORT_INDEXED, REPORT_NEEDS_OCR, REPORT_PARTIAL, REPORT_PASSWORD,
    REPORT_SKIPPED_SENSITIVE, REPORT_STATUSES, REPORT_TOO_LARGE, REPORT_UNSUPPORTED, SKIPPED_DIRECTORIES,
    SOURCE_BROWSING, SOURCE_CONNECTOR, SOURCE_FOLDER, SOURCE_MAIL, SPARSE_CANDIDATES, STATUS_INDEXING, STATUS_READY,
    STATUS_WAITING,
    SearchHit, _redacted_rows, _to_blob, classify_import_error, file_hash, import_status, passes_filters
)
from engine.knowledge.index_search import SearchMixin
from engine.knowledge.index_sources import SourcesMixin
from engine.core.service_views import ChatMemory

logger = logging.getLogger(__name__)


# Columns and tables added after the first version of the index (step 1 of its numbered migrations, AR-16)
ADDED_COLUMNS = {
    "knowledge_files": [("index_version", "INTEGER NOT NULL DEFAULT 1"), ("ocr_status", "TEXT"), ("title", "TEXT"),
                        ("content_hash", "TEXT"), ("extractor", "TEXT"), ("quality", "TEXT"), ("author", "TEXT"),
                        ("doc_date", "TEXT")],
    "knowledge_chunks": [("header", "TEXT")],
    "knowledge_sources": [("notice", "TEXT"),      # JSON {"text","key","params"}: e.g. OCR not installed
                          ("sync_enabled", "INTEGER NOT NULL DEFAULT 1"),   # refreshed by the periodic job
                          ("refresh_hours", "REAL"),                       # NULL = the global interval
                          ("kind", "TEXT"),           # NULL / "folder" | "mail" (IMAP mirror) | "browsing" | "connector"
                          ("remote", "TEXT")],        # mail: JSON {"folders": [...]}; connector: {"service", "location"...}
}
# Columns of the tables created by step 1 (below): added after their CREATE, for databases that already had them
ADDED_LATER = {"knowledge_collections": [("description", "TEXT"), ("instructions", "TEXT"), ("model", "TEXT")]}


def _baseline(conn) -> None:
    """Version 1: the checks every start ran before numbered steps (idempotent)."""
    add_columns(conn, ADDED_COLUMNS)
    conn.execute("""CREATE TABLE IF NOT EXISTS knowledge_collections (
        id TEXT PRIMARY KEY, user_id TEXT, name TEXT NOT NULL, created_at TEXT NOT NULL)""")
    add_columns(conn, ADDED_LATER)
    conn.execute("""CREATE TABLE IF NOT EXISTS knowledge_collection_sources (
        collection_id TEXT NOT NULL, source_id TEXT NOT NULL, PRIMARY KEY (collection_id, source_id))""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_knowledge_collections_user ON knowledge_collections(user_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_knowledge_files_version ON knowledge_files(source_id, index_version)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_knowledge_files_hash ON knowledge_files(content_hash)")
    conn.execute("""CREATE TABLE IF NOT EXISTS knowledge_import_reports (
        source_id TEXT NOT NULL, path TEXT NOT NULL, status TEXT NOT NULL, detail TEXT, updated_at TEXT NOT NULL,
        PRIMARY KEY (source_id, path))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS knowledge_collection_members (
        collection_id TEXT NOT NULL, user_id TEXT NOT NULL, added_at TEXT NOT NULL,
        PRIMARY KEY (collection_id, user_id))""")
    # Files the owner left out of a collection (e.g. after the sensitive-data check before sharing)
    conn.execute("""CREATE TABLE IF NOT EXISTS knowledge_collection_exclusions (
        collection_id TEXT NOT NULL, path TEXT NOT NULL, PRIMARY KEY (collection_id, path))""")


def _whole_small_documents(conn) -> None:
    """Version 2 (FEAT-6): a collection's switch that puts its small documents whole into the automatic document
    context, and its own size limit (NULL = knowledge.whole_small_document_chars). Off for every existing one; an
    older engine reads the rows unchanged (SELECT * hands it two more keys it never uses)."""
    add_columns(conn, {"knowledge_collections": [("whole_small_documents", "INTEGER NOT NULL DEFAULT 0"),
                                                 ("whole_document_limit", "INTEGER")]})


def _collection_groups(conn) -> None:
    """Version 3 (PC-4.3): the groups a collection is shared with (index_collection_groups.py): its owning group
    (access "owner", its members may write) and per-group grants ("read" | "write"). A new table only: no row = no
    group sharing, as before; an older engine never reads it and starts on this database unchanged."""
    conn.execute("""CREATE TABLE IF NOT EXISTS knowledge_collection_groups (
        collection_id TEXT NOT NULL, group_id TEXT NOT NULL, access TEXT NOT NULL, added_at TEXT NOT NULL,
        PRIMARY KEY (collection_id, group_id))""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_knowledge_collection_groups_group "
                 "ON knowledge_collection_groups(group_id)")


def _collection_vector_stores(conn) -> None:
    """Version 4 (FEAT-22): a collection's own vector store (NULL = knowledge.vector_store) and the namespace it reads
    there (NULL = its own id; a collection another computer published, linked by the owner). Two NULL columns: every
    existing collection stays in the local index; an older engine reads the rows unchanged (two more keys)."""
    add_columns(conn, {"knowledge_collections": [("vector_store", "TEXT"), ("store_namespace", "TEXT")]})


# The index's numbered migration steps (engine/storage/migrations.py): a schema change is a NEW step appended here
KNOWLEDGE_STEPS = (
    Step(1, "baseline: added columns, collections, import reports, exclusions", _baseline),
    Step(2, "knowledge_collections.whole_small_documents + whole_document_limit (FEAT-6)", _whole_small_documents),
    Step(3, "knowledge_collection_groups: a collection's owning group and read / write grants (PC-4.3)",
         _collection_groups),
    Step(4, "knowledge_collections.vector_store + store_namespace (FEAT-22)", _collection_vector_stores),
)


class KnowledgeIndex(SourcesMixin, CollectionsMixin, IndexingMixin, SearchMixin):
    """
    The index of the user's folders: this class keeps the state (database, embedding client, caches, locks) and the
    schema; sources (index_sources.py), collections (index_collections.py), incremental indexing (index_build.py)
    and search (index_search.py) are its mixins.
    """

    def __init__(self, database: Database, client: OllamaClient, embedding_model: str, excluded_dirs: list[Path],
                 options=None, vision=None, residency=None, gpu_probe=None):
        self._db = database
        self._client = client
        self._model = embedding_model
        self._excluded = [p.resolve() for p in excluded_dirs]
        self.options = options or KnowledgeSettings()   # knowledge: section of the settings
        self.vision = vision
        self.residency = residency                 # wired by services (engine/llm/residency/residency.py)
        self._gpu_probe = gpu_probe
        self._reranker = None
        # () -> the reranker's llama-server configuration (reranker_server.llama_config; wired by services, None = no
        # llamacpp reranker backend)
        self.reranker_llama = None
        self.evidence = EvidenceRegistry()         # searches of the turn in progress, per chat (evidence card)
        self.mail_syncer = None                    # engine/knowledge/mail_source.MailSyncer (wired by services)
        self.mail_dir: Path | None = None          # where the mirrors of the mailbox sources live (data/knowledge_mail)
        self.browsing_dir: Path | None = None      # where the saved pages of the Browsing sources live (data/knowledge_browsing)
        # Document connectors (PC-4.5): engine/integrations/connectors/doc_sync.ConnectorSyncer and its mirrors
        # (data/knowledge_connectors), wired by engine/app/document_sources.py
        self.connector_syncer = None
        self.connector_dir: Path | None = None
        # FEAT-22 (vector_stores/, knowledge.pgvector): the data folder (the local PostgreSQL's password file) and the
        # store of the collections kept outside the index (None = made from the settings at the first use)
        self.data_dir: Path | None = None
        self.vector_store = None
        self._matrix_cache: dict[str | None, tuple[np.ndarray, list[str], np.ndarray]] = {}
        self._positions: dict[str | None, tuple[list[str], dict[str, int]]] = {}   # user -> (ids, chunk id -> row)
        self._locks: dict[str, asyncio.Lock] = {}
        self._matrix_locks: dict[str | None, asyncio.Lock] = {}   # one matrix build per user at a time
        self._matrix_generation = 0               # bumped at every invalidation: a build that raced one is not cached
        nomic = "nomic" in embedding_model
        self._document_prefix = NOMIC_DOCUMENT_PREFIX if nomic else ""
        self._query_prefix = NOMIC_QUERY_PREFIX if nomic else embedding_prompts.query_text(embedding_model, "")
        self._schema_generation = None
        self._ensure_schema()

    def invalidate_cache(self) -> None:
        """Drop every user's cached search matrix."""
        self._matrix_generation += 1
        self._matrix_cache.clear()

    def _drop_matrix(self, user_id: str | None) -> None:
        """Drop one user's cached search matrix (their sources changed)."""
        self._matrix_generation += 1
        self._matrix_cache.pop(user_id, None)

    # ------------------------------------------------------------------ #
    # Schema (numbered migration steps, KNOWLEDGE_STEPS; full-text index with the chunk headers)
    # ------------------------------------------------------------------ #

    def _ensure_schema(self) -> None:
        """
        The index's numbered migration steps (KNOWLEDGE_STEPS; version in the main file's `meta` table, AR-16), again
        after a restore (a new database generation); then the full-text index with the chunk headers (optional FTS5).
        """
        generation = getattr(self._db, "generation", 0)
        if self._schema_generation == generation:
            return
        self._db.migrate(KNOWLEDGE_STEPS, "knowledge_index")
        try:
            self._fts_with_header()
        except Exception as exc:                      # SQLite without FTS5: dense search only
            logger.warning("Full-text index of the documents not upgraded: %s", exc)
        self._schema_generation = generation

    def _fts_with_header(self) -> None:
        """The full-text index covers the contextual header too (rebuilt once from the stored chunks)."""
        with self._db.transaction() as conn:
            columns = {row[1] for row in conn.execute("PRAGMA table_info(knowledge_chunks_fts)")}
            if "header" in columns:
                return
            conn.execute("DROP TRIGGER IF EXISTS knowledge_chunks_ai")
            conn.execute("DROP TRIGGER IF EXISTS knowledge_chunks_ad")
            conn.execute("DROP TABLE IF EXISTS knowledge_chunks_fts")
            conn.execute("CREATE VIRTUAL TABLE knowledge_chunks_fts USING fts5(header, text, content='knowledge_chunks', "
                         "content_rowid='rowid')")
            conn.execute("""CREATE TRIGGER knowledge_chunks_ai AFTER INSERT ON knowledge_chunks BEGIN
                INSERT INTO knowledge_chunks_fts(rowid, header, text) VALUES (new.rowid, new.header, new.text); END""")
            conn.execute("""CREATE TRIGGER knowledge_chunks_ad AFTER DELETE ON knowledge_chunks BEGIN
                INSERT INTO knowledge_chunks_fts(knowledge_chunks_fts, rowid, header, text)
                VALUES ('delete', old.rowid, old.header, old.text); END""")
            conn.execute("INSERT INTO knowledge_chunks_fts(knowledge_chunks_fts) VALUES ('rebuild')")
        logger.info("Full-text index of the documents rebuilt with the chunk headers")


def chat_search_scope(services: ChatMemory, conversation: dict | None, user_id: str | None) -> tuple[str | None, str | None, str | None]:
    """
    Whose documents a chat searches: (owner user id, only source id, collection id).
    A chat in a project shared by another user sees only that project's folder; otherwise the user's own
    documents, limited to the collection selected in the chat (None = all).
    """
    project_id = (conversation or {}).get("project_id")
    project = services.projects.get(project_id) if project_id else None
    if project and project["user_id"] != user_id and project.get("knowledge_source_id"):
        return project["user_id"], project["knowledge_source_id"], None
    collection_id = (conversation or {}).get("knowledge_collection") or None
    knowledge = getattr(services, "knowledge", None)
    if collection_id and user_id is not None and knowledge is not None:
        # A collection another user shared with this one: their documents are searched (read-only)
        shared = knowledge.collection_for_user(collection_id, user_id)
        if shared and shared["user_id"] != user_id:
            return shared["user_id"], None, collection_id
    return user_id, None, collection_id


def format_hit(number: int, hit: SearchHit) -> str:
    """One excerpt as the search_documents tool returns it (the grounding check parses this format)."""
    header = f"{hit.header}\n" if hit.header and hit.header != Path(hit.path).name else ""
    return f"[{number}] {hit.citation()} (relevance {hit.score})\n{header}{hit.text}"


def format_hits_for_prompt(hits: list[SearchHit], max_chars: int = 900) -> str:
    """Excerpts of the documents to show to the agent, with the source to cite."""
    if not hits:
        return ""
    whole = [bool(getattr(hit, "whole", False)) for hit in hits]      # a collection's whole small document: never cut
    blocks = [f"[{i}] {hit.citation()} — relevance {hit.score}\n{hit.text if whole[i - 1] else hit.text[:max_chars]}"
              for i, hit in enumerate(hits, 1)]
    what = "relevant excerpts and whole documents" if any(whole) else "relevant excerpts"
    return (f"## From the user's documents ({what}; cite them with [n] and the path if you use them)\n"
            + "\n\n".join(blocks))


def describe_age(iso: str | None) -> str:
    if not iso:
        return "never"
    return datetime.fromisoformat(iso).astimezone().strftime("%d/%m/%Y %H:%M")

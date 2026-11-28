"""
Browsing memory: the pages a user asked about through the browser extension, kept to be found again later
("the article about X I read last week"), like the browser memories of some AI browsers. Opt-in twice:

  integrations.browser_extension.browsing_memory   the owner offers it (false by default: never stored, no switch)
  per-user switch (Settings > Integrations)         each user turns it on for themselves (off by default)

Only a page the user sent WITH its text (the extension reads it on the user's click) is kept: the text the engine
received, secrets already masked, saved as a Markdown file with the title, the address and the date

    data/knowledge_browsing/<source id>/<title>--<key>.md       key = hash of the page address (a page read again
                                                                 replaces its copy: the date is the last reading)

in a document source of kind "browsing" owned by the user and linked to their collection "Browsing". The document
index treats it like any folder (incremental: only the new page is embedded, the only cost), so the existing document
search finds it, with the reading date in the chunk header. The user lists and removes the pages from Settings >
Integrations (or removes the whole source from the Documents panel); the files are CarlEgid's own copies of web pages,
removed only on the user's request.
"""

from __future__ import annotations

import hashlib
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from engine.core.ids import new_id, utc_now_iso
from engine.core.settings import integration_options
from engine.knowledge.knowledge_index import SOURCE_BROWSING, STATUS_WAITING, KnowledgeIndex
from engine.storage.database import Database

logger = logging.getLogger(__name__)

COLLECTION_NAME = "Browsing"
ENTRY_SUFFIX = ".md"
ENTRY_ID = re.compile(r"^[0-9a-f]{16}$")
ADDRESS_PREFIX = "Address: "
READ_PREFIX = "Read on: "
MAX_TITLE_CHARS = 120
SLUG_CHARS = 60


def offered(settings) -> bool:
    """The owner offers the Browsing memory (integrations.browser_extension.browsing_memory)."""
    return bool(integration_options(settings, "browser_extension").get("browsing_memory", False))


def entry_key(url: str, text: str) -> str:
    """Id of a page: the hash of its address (the text when there is none)."""
    basis = (url or "").strip() or text[:4000]
    return hashlib.sha256(basis.encode("utf-8", "replace")).hexdigest()[:16]


def _slug(title: str) -> str:
    slug = re.sub(r"[^\w\- ]+", " ", title or "", flags=re.UNICODE)
    slug = re.sub(r"\s+", " ", slug).strip()[:SLUG_CHARS].strip()
    return slug or "page"


class BrowsingMemory:
    """Per-user switch, saving, listing and removal of the Browsing pages (on top of the document index)."""

    def __init__(self, database: Database, knowledge: KnowledgeIndex, base_dir: Path):
        self._db = database
        self._knowledge = knowledge
        self._base = Path(base_dir)
        with self._db.transaction() as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS browsing_memory_users (
                user_key TEXT PRIMARY KEY, enabled INTEGER NOT NULL DEFAULT 0, collection_id TEXT,
                updated_at TEXT NOT NULL)""")

    @staticmethod
    def _key(user_id: str | None) -> str:
        return user_id or ""                     # "" = the guest (the owner at this computer)

    # ------------------------------------------------------------------ #
    # Per-user switch
    # ------------------------------------------------------------------ #

    def enabled(self, user_id: str | None) -> bool:
        rows = self._db.query("SELECT enabled FROM browsing_memory_users WHERE user_key = ?", (self._key(user_id),))
        return bool(rows and rows[0]["enabled"])

    def set_enabled(self, user_id: str | None, enabled: bool) -> None:
        """Turning it off stops the saving at once; the pages already kept stay until the user removes them."""
        with self._db.transaction() as conn:
            conn.execute("""INSERT INTO browsing_memory_users (user_key, enabled, updated_at) VALUES (?, ?, ?)
                            ON CONFLICT(user_key) DO UPDATE SET enabled = excluded.enabled, updated_at = excluded.updated_at""",
                         (self._key(user_id), int(bool(enabled)), utc_now_iso()))

    # ------------------------------------------------------------------ #
    # Source and collection of the user
    # ------------------------------------------------------------------ #

    def source(self, user_id: str | None, create: bool = False) -> dict[str, Any] | None:
        """The user's Browsing source (created with its folder and its collection when create=True)."""
        rows = self._db.query("SELECT * FROM knowledge_sources WHERE kind = ? AND user_id IS ?", (SOURCE_BROWSING, user_id))
        if rows:
            source = dict(rows[0])
        elif not create:
            return None
        else:
            source_id = new_id()
            folder = (self._base / source_id).resolve()
            folder.mkdir(parents=True, exist_ok=True)
            with self._db.transaction() as conn:
                # sync off: the periodic refresh has nothing to fetch, the pages are indexed when they are saved
                conn.execute("INSERT INTO knowledge_sources (id, user_id, path, status, created_at, kind, sync_enabled) "
                             "VALUES (?, ?, ?, ?, ?, ?, 0)",
                             (source_id, user_id, str(folder), STATUS_WAITING, utc_now_iso(), SOURCE_BROWSING))
            source = dict(self._db.query("SELECT * FROM knowledge_sources WHERE id = ?", (source_id,))[0])
        if create:
            self._link_collection(user_id, source["id"])
        return source

    def _link_collection(self, user_id: str | None, source_id: str) -> None:
        """The source belongs to the user's "Browsing" collection (kept by id: the user may rename it)."""
        rows = self._db.query("SELECT collection_id FROM browsing_memory_users WHERE user_key = ?", (self._key(user_id),))
        collection = self._knowledge.get_collection(rows[0]["collection_id"], user_id) if rows and rows[0]["collection_id"] else None
        if collection is None:
            collection = self._knowledge.find_collection(COLLECTION_NAME, user_id) or \
                self._knowledge.create_collection(COLLECTION_NAME, user_id)
            with self._db.transaction() as conn:
                conn.execute("""INSERT INTO browsing_memory_users (user_key, enabled, collection_id, updated_at)
                                VALUES (?, 0, ?, ?) ON CONFLICT(user_key) DO UPDATE SET collection_id = excluded.collection_id""",
                             (self._key(user_id), collection["id"], utc_now_iso()))
        with self._db.transaction() as conn:
            conn.execute("INSERT OR IGNORE INTO knowledge_collection_sources (collection_id, source_id) VALUES (?, ?)",
                         (collection["id"], source_id))

    def _folder(self, user_id: str | None) -> Path | None:
        source = self.source(user_id)
        if not source:
            return None
        folder = Path(source["path"]).resolve()
        return folder if folder.parent == self._base.resolve() and folder.is_dir() else None

    # ------------------------------------------------------------------ #
    # Pages
    # ------------------------------------------------------------------ #

    def remember(self, user_id: str | None, title: str, url: str, text: str, when: datetime | None = None) -> dict | None:
        """
        Saves a page the user sent with its text (the caller checked that the owner offers it); None when the user's
        switch is off or there is no text. Returns the source to index.
        """
        text = (text or "").strip()
        if not text or not self.enabled(user_id):
            return None
        source = self.source(user_id, create=True)
        folder = self._folder(user_id)
        if folder is None:
            return None
        key = entry_key(url, text)
        for previous in folder.glob(f"*--{key}{ENTRY_SUFFIX}"):      # the same page read again: the new copy replaces it
            previous.unlink(missing_ok=True)
        title = " ".join((title or url or "Web page").split())[:MAX_TITLE_CHARS]
        moment = (when or datetime.now()).strftime("%Y-%m-%d %H:%M")
        head = [f"# {title}", ""]
        if url:
            head.append(f"{ADDRESS_PREFIX}{url}")
        head += [f"{READ_PREFIX}{moment}", "", ""]
        (folder / f"{_slug(title)}--{key}{ENTRY_SUFFIX}").write_text("\n".join(head) + text + "\n", encoding="utf-8")
        return source

    def entries(self, user_id: str | None) -> list[dict[str, Any]]:
        """The kept pages of the user, the most recent first: id, title, address, reading date, size."""
        folder = self._folder(user_id)
        if folder is None:
            return []
        found = []
        for path in folder.glob(f"*--*{ENTRY_SUFFIX}"):
            key = path.stem.rsplit("--", 1)[-1]
            if not ENTRY_ID.match(key):
                continue
            title, url, read_at = path.stem.rsplit("--", 1)[0], "", ""
            try:
                with path.open(encoding="utf-8", errors="replace") as handle:
                    head = [handle.readline().rstrip("\n") for _ in range(5)]
                size = path.stat().st_size
            except OSError:
                continue
            for line in head:
                if line.startswith("# "):
                    title = line[2:].strip()
                elif line.startswith(ADDRESS_PREFIX):
                    url = line[len(ADDRESS_PREFIX):].strip()
                elif line.startswith(READ_PREFIX):
                    read_at = line[len(READ_PREFIX):].strip()
            found.append({"id": key, "title": title, "url": url, "read_at": read_at, "bytes": size})
        found.sort(key=lambda entry: entry["read_at"], reverse=True)
        return found

    def remove(self, user_id: str | None, entry_id: str) -> dict | None:
        """Removes one kept page of the user (their explicit request); returns the source to re-index, None if absent."""
        if not ENTRY_ID.match(entry_id or ""):
            return None
        folder = self._folder(user_id)
        if folder is None:
            return None
        matches = list(folder.glob(f"*--{entry_id}{ENTRY_SUFFIX}"))
        for path in matches:
            path.unlink(missing_ok=True)
        return self.source(user_id) if matches else None

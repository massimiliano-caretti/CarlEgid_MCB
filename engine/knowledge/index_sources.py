"""
Sources of the knowledge index: folders, mailboxes and document connectors added, listed, updated and removed, the
per-file import report, the sources due for a sync and the documents' paths (a mixin of KnowledgeIndex).
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import time
from datetime import datetime
from pathlib import Path
from typing import Any


from engine.core.i18n import msg
from engine.core.ids import new_id, utc_now_iso
from engine.knowledge.index_model import (
    INDEX_VERSION, REPORT_INDEXED, REPORT_STATUSES, REPORT_UNSUPPORTED, SOURCE_BROWSING, SOURCE_CONNECTOR,
    SOURCE_FOLDER, SOURCE_MAIL, STATUS_WAITING, logger
)
from engine.knowledge.index_connectors import ConnectorSourcesMixin


class SourcesMixin(ConnectorSourcesMixin):
    """Sources (folders, mailboxes, document connectors) and their per-file import report."""

    # ------------------------------------------------------------------ #
    # Sources (folders)
    # ------------------------------------------------------------------ #

    def add_source(self, path: str, user_id: str | None, collection_id: str | None = None) -> dict[str, Any]:
        folder = Path(os.path.expanduser(path)).resolve()
        if not folder.is_dir():
            raise ValueError(msg("Folder not found: {folder}", folder=folder))
        existing = self._db.query("SELECT * FROM knowledge_sources WHERE path = ? AND user_id IS ?", (str(folder), user_id))
        if existing:
            source = dict(existing[0])
        else:
            source_id = new_id()
            with self._db.transaction() as conn:
                conn.execute("INSERT INTO knowledge_sources (id, user_id, path, status, created_at) VALUES (?, ?, ?, ?, ?)",
                             (source_id, user_id, str(folder), STATUS_WAITING, utc_now_iso()))
            source = self.get_source(source_id)
        if collection_id and self.get_collection(collection_id, user_id):
            with self._db.transaction() as conn:
                conn.execute("INSERT OR IGNORE INTO knowledge_collection_sources (collection_id, source_id) VALUES (?, ?)",
                             (collection_id, source["id"]))
        return source

    def add_mail_source(self, folders: list[str], user_id: str | None, collection_id: str | None = None) -> dict[str, Any]:
        """
        An IMAP mailbox as a source (engine/knowledge/mail_source.py): the chosen folders are mirrored as .eml files
        in data/knowledge_mail/<id>/ and indexed like a folder. One mailbox source per user (its folders can change).
        """
        if self.mail_dir is None:
            raise ValueError(msg("Mailbox sources are not available"))
        chosen = [str(folder).strip() for folder in folders if str(folder).strip()]
        if not chosen:
            raise ValueError(msg("Choose at least one mail folder"))
        existing = self._db.query("SELECT * FROM knowledge_sources WHERE kind = ? AND user_id IS ?", (SOURCE_MAIL, user_id))
        if existing:
            source = dict(existing[0])
            with self._db.transaction() as conn:
                conn.execute("UPDATE knowledge_sources SET remote = ? WHERE id = ?", (json.dumps({"folders": chosen}), source["id"]))
        else:
            source_id = new_id()
            mirror = (self.mail_dir / source_id).resolve()
            mirror.mkdir(parents=True, exist_ok=True)
            with self._db.transaction() as conn:
                conn.execute("INSERT INTO knowledge_sources (id, user_id, path, status, created_at, kind, remote) "
                             "VALUES (?, ?, ?, ?, ?, ?, ?)", (source_id, user_id, str(mirror), STATUS_WAITING, utc_now_iso(),
                                                             SOURCE_MAIL, json.dumps({"folders": chosen})))
            source = {"id": source_id}
        if collection_id and self.get_collection(collection_id, user_id):
            with self._db.transaction() as conn:
                conn.execute("INSERT OR IGNORE INTO knowledge_collection_sources (collection_id, source_id) VALUES (?, ?)",
                             (collection_id, source["id"]))
        return self._public_source(self._db.query("SELECT * FROM knowledge_sources WHERE id = ?", (source["id"],))[0])

    @staticmethod
    def mail_folders_of(source: dict[str, Any]) -> list[str]:
        try:
            remote = json.loads(source.get("remote") or "{}") if isinstance(source.get("remote"), str) else (source.get("remote") or {})
        except (TypeError, ValueError):
            remote = {}
        return [str(folder) for folder in remote.get("folders") or []]

    async def _sync_mail(self, source: dict[str, Any]) -> str | None:
        """Mirror of a mailbox source brought up to date; returns a JSON notice when the mailbox could not be read."""
        if self.mail_syncer is None:
            return json.dumps({"text": "Mailbox sources are not available", "key": "Mailbox sources are not available", "params": {}})
        try:
            stats = await asyncio.to_thread(self.mail_syncer.sync, self.mail_folders_of(source), Path(source["path"]))
            logger.info("Mailbox mirror updated: %s", stats)
            return None
        except Exception as exc:                            # offline, password missing, login refused: index what is there
            logger.info("Mailbox not synchronised: %s", exc)
            template = "The mailbox could not be read: {error}"
            return json.dumps({"text": msg(template, error=str(exc)), "key": template, "params": {"error": str(exc)}})

    def get_source(self, source_id: str) -> dict[str, Any] | None:
        rows = self._db.query("SELECT * FROM knowledge_sources WHERE id = ?", (source_id,))
        return dict(rows[0]) if rows else None

    def _public_source(self, row) -> dict[str, Any]:
        source = dict(row)
        try:
            source["notice"] = json.loads(source["notice"]) if source.get("notice") else None
        except (TypeError, ValueError):
            source["notice"] = None
        source["kind"] = source.get("kind") or SOURCE_FOLDER
        source["folders"] = self.mail_folders_of(source) if source["kind"] == SOURCE_MAIL else []
        if source["kind"] == SOURCE_CONNECTOR:
            source["connector"] = self.connector_of(source)
        source.pop("remote", None)
        source["report"] = self._report_summary(source["id"])
        return source

    # ------------------------------------------------------------------ #
    # Per-file import report
    # ------------------------------------------------------------------ #

    def _report_summary(self, source_id: str) -> dict[str, int]:
        """Number of files per report status (unsupported: number of files, not of extensions)."""
        summary: dict[str, int] = {}
        for row in self._db.query("SELECT status, detail FROM knowledge_import_reports WHERE source_id = ?", (source_id,)):
            count = int(row["detail"]) if row["status"] == REPORT_UNSUPPORTED and str(row["detail"] or "").isdigit() else 1
            summary[row["status"]] = summary.get(row["status"], 0) + count
        return summary

    def _write_reports(self, source_id: str, reports: dict[str, tuple[str, str]], keep: set[str]) -> None:
        """Upserts the reports of this run and drops the rows of files that no longer exist (keep: current paths)."""
        now = utc_now_iso()
        with self._db.transaction() as conn:
            existing = [r["path"] for r in conn.execute("SELECT path FROM knowledge_import_reports WHERE source_id = ?", (source_id,))]
            gone = [path for path in existing if path not in keep and path not in reports]
            conn.executemany("DELETE FROM knowledge_import_reports WHERE source_id = ? AND path = ?", [(source_id, p) for p in gone])
            conn.executemany("INSERT OR REPLACE INTO knowledge_import_reports (source_id, path, status, detail, updated_at) "
                             "VALUES (?, ?, ?, ?, ?)", [(source_id, path, status, detail, now) for path, (status, detail) in reports.items()])

    def import_report(self, source_id: str, user_id: str | None) -> dict[str, Any] | None:
        """The report of a folder for the Documents panel: problems first, then the indexed files (None: not the user's)."""
        source = self.get_source(source_id)
        if not source or source["user_id"] != user_id:
            return None
        rows = [dict(row) for row in self._db.query(
            "SELECT path, status, detail, updated_at FROM knowledge_import_reports WHERE source_id = ? ORDER BY path", (source_id,))]
        order = {status: index for index, status in enumerate(REPORT_STATUSES)}
        rows.sort(key=lambda row: (row["status"] == REPORT_INDEXED, -order.get(row["status"], 0), row["path"]))
        return {"source_id": source_id, "path": source["path"], "summary": self._report_summary(source_id), "files": rows}

    def list_sources(self, user_id: str | None) -> list[dict[str, Any]]:
        rows = self._db.query(
            """SELECT s.*, (SELECT COUNT(*) FROM knowledge_files f WHERE f.source_id = s.id AND f.index_version < ?)
                 AS outdated,
               (SELECT group_concat(cs.collection_id) FROM knowledge_collection_sources cs WHERE cs.source_id = s.id)
                 AS collection_ids
               FROM knowledge_sources s WHERE s.user_id IS ? ORDER BY s.created_at""", (INDEX_VERSION, user_id))
        sources = []
        for row in rows:
            source = self._public_source(row)
            source["collection_ids"] = [c for c in (source.get("collection_ids") or "").split(",") if c]
            sources.append(source)
        return sources

    def all_sources(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self._db.query("SELECT * FROM knowledge_sources")]

    def remove_source(self, source_id: str, user_id: str | None) -> bool:
        source = self.get_source(source_id)
        if not source or source["user_id"] != user_id:
            return False
        if source.get("kind") == SOURCE_MAIL and self.mail_dir is not None:
            mirror = Path(source["path"]).resolve()
            if mirror.parent == self.mail_dir.resolve():          # only the mirror CarlEgid created
                shutil.rmtree(mirror, ignore_errors=True)
        if source.get("kind") == SOURCE_CONNECTOR and self.connector_dir is not None:
            mirror = Path(source["path"]).resolve()
            if mirror.parent == self.connector_dir.resolve():     # only the mirror CarlEgid created
                shutil.rmtree(mirror, ignore_errors=True)
        if source.get("kind") == SOURCE_BROWSING and self.browsing_dir is not None:
            saved = Path(source["path"]).resolve()
            if saved.parent == self.browsing_dir.resolve():       # only the page copies CarlEgid saved
                shutil.rmtree(saved, ignore_errors=True)
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM knowledge_chunks WHERE source_id = ?", (source_id,))
            conn.execute("DELETE FROM knowledge_files WHERE source_id = ?", (source_id,))
            conn.execute("DELETE FROM knowledge_import_reports WHERE source_id = ?", (source_id,))
            conn.execute("DELETE FROM knowledge_collection_sources WHERE source_id = ?", (source_id,))
            conn.execute("DELETE FROM knowledge_sources WHERE id = ?", (source_id,))
        self._drop_matrix(user_id)
        return True

    def update_source(self, source_id: str, user_id: str | None, sync_enabled: bool | None = None,
                      refresh_hours: float | None = None) -> dict[str, Any] | None:
        """Per-folder sync settings: on/off and the refresh interval in hours (None = unchanged / the global one)."""
        source = self.get_source(source_id)
        if not source or source["user_id"] != user_id:
            return None
        fields: dict[str, Any] = {}
        if sync_enabled is not None:
            fields["sync_enabled"] = int(bool(sync_enabled))
        if refresh_hours is not None:
            fields["refresh_hours"] = max(0.25, float(refresh_hours)) if refresh_hours else None
        if fields:
            assignments = ", ".join(f"{k} = ?" for k in fields)
            with self._db.transaction() as conn:
                conn.execute(f"UPDATE knowledge_sources SET {assignments} WHERE id = ?", (*fields.values(), source_id))
        return self._public_source(self._db.query("SELECT * FROM knowledge_sources WHERE id = ?", (source_id,))[0])

    def due_sources(self, now: float | None = None, default_hours: float = 6.0) -> list[dict[str, Any]]:
        """The folders the periodic refresh should index now: sync on, and older than their interval (or never)."""
        now = time.time() if now is None else now
        due = []
        for row in self._db.query("SELECT * FROM knowledge_sources ORDER BY created_at"):
            source = dict(row)
            if not int(source.get("sync_enabled") if source.get("sync_enabled") is not None else 1):
                continue
            hours = float(source.get("refresh_hours") or default_hours)
            last = source.get("last_indexed_at")
            try:
                last_ts = datetime.fromisoformat(str(last).replace("Z", "+00:00")).timestamp() if last else 0.0
            except ValueError:
                last_ts = 0.0
            if now - last_ts >= hours * 3600:
                due.append(source)
        return due

    def document_path_for(self, raw_path: str, user_id: str | None) -> Path | None:
        """
        The file of an indexed document the user may open: it must exist under one of the user's own folders or
        of a folder of a collection shared with them (the citations of the answers link here).
        """
        if not raw_path:
            return None
        path = Path(os.path.expanduser(raw_path)).resolve()
        folders = [Path(row["path"]) for row in self._db.query("SELECT path FROM knowledge_sources WHERE user_id IS ?", (user_id,))]
        if not path.is_file():
            return None
        if any(path == folder or path.is_relative_to(folder) for folder in folders):
            return path
        shared = [] if user_id is None else self._db.query(
            """SELECT c.id, c.user_id FROM knowledge_files f
               JOIN knowledge_collection_sources cs ON cs.source_id = f.source_id
               JOIN knowledge_collection_members m ON m.collection_id = cs.collection_id
               JOIN knowledge_collections c ON c.id = cs.collection_id
               WHERE m.user_id = ? AND f.path = ? AND NOT EXISTS (
                   SELECT 1 FROM knowledge_collection_exclusions x WHERE x.collection_id = cs.collection_id
                   AND x.path = f.path)""", (user_id, str(path)))
        # Another user's shared folder: only its indexed documents (never the files the indexer skipped, e.g. .env,
        # keys, technical folders), and only through a collection this account's groups let it use (FEAT-19), the
        # same check as the search: a citation never opens what the search would not have shown
        if any(self._usable(user_id, dict(row)) for row in shared):
            return path
        return None

    def _set_status(self, source_id: str, status: str, **extra: Any) -> None:
        fields = {"status": status, **extra}
        assignments = ", ".join(f"{k} = ?" for k in fields)
        with self._db.transaction() as conn:
            conn.execute(f"UPDATE knowledge_sources SET {assignments} WHERE id = ?", (*fields.values(), source_id))

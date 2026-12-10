"""
Document connectors as sources of the knowledge index (PC-4.5): a OneDrive or Google Drive folder, a SharePoint
document library or a Confluence space mirrored into data/knowledge_connectors/<source id>/ and indexed like a
folder (a mixin of KnowledgeIndex, used by index_sources.SourcesMixin).

The source row keeps kind "connector" and remote = JSON {"service", "location", "site", "folder", "label"}:
  service   onedrive | sharepoint | gdrive | confluence (connector_source.SERVICES)
  location  OneDrive: a folder path ("" = the whole drive); SharePoint: the id of a document library (a drive);
            Google Drive: a folder id ("root" = My Drive); Confluence: a space key
  site      SharePoint only: the site ("contoso.sharepoint.com:/sites/Team" or its id)
  folder    OneDrive / SharePoint: a folder path inside the library ("" = all of it)
  label     what the Documents panel shows ("Team / Documents", "Engineering space")
Before each indexing the mirror is synchronised by the connector syncer (engine/integrations/connectors/doc_sync.py,
wired by engine/app/document_sources.py); a sync that fails leaves the mirror and the index as they are, with a
notice, and never stops the hourly refresh.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from engine.core.i18n import mark, msg
from engine.core.ids import new_id, utc_now_iso
from engine.knowledge.connector_source import MB, SERVICES, SyncLimits
from engine.knowledge.index_model import SOURCE_CONNECTOR, STATUS_WAITING, logger

REMOTE_FIELDS = ("service", "location", "site", "folder", "label")
MAX_FIELD = 400


def _notice(template: str, **params: Any) -> str:
    return json.dumps({"text": str(msg(template, **params)), "key": template,
                       "params": {k: v if isinstance(v, (int, float)) else str(v) for k, v in params.items()}},
                      ensure_ascii=False)


def clean_remote(service: str, location: str, site: str = "", folder: str = "", label: str = "") -> dict[str, str]:
    """The remote of a connector source, checked (ValueError with a message for the interface)."""
    values = {"service": str(service or "").strip().lower(), "location": str(location or "").strip(),
              "site": str(site or "").strip(), "folder": str(folder or "").strip().strip("/"),
              "label": str(label or "").strip()}
    if values["service"] not in SERVICES:
        raise ValueError(msg("Unknown document service: {service}", service=values["service"][:40]))
    for name, value in values.items():
        if len(value) > MAX_FIELD or any(ord(char) < 32 for char in value):
            raise ValueError(msg("Not a usable value for {field}", field=name))
    if ".." in values["folder"].split("/") or ".." in values["location"].split("/"):
        raise ValueError(msg("Not a usable value for {field}", field="folder"))
    if values["service"] == "gdrive" and not values["location"]:
        values["location"] = "root"
    if values["service"] == "sharepoint" and not (values["site"] and values["location"]):
        raise ValueError(msg("Choose a SharePoint site and one of its document libraries"))
    if values["service"] == "confluence" and not values["location"]:
        raise ValueError(msg("Choose a Confluence space"))
    return values


class ConnectorSourcesMixin:
    """Connector sources: added, described and synchronised before their indexing."""

    def add_connector_source(self, service: str, location: str, user_id: str | None, *, site: str = "",
                             folder: str = "", label: str = "", refresh_hours: float | None = None,
                             collection_id: str | None = None) -> dict[str, Any]:
        """
        A connector's root as a source: mirrored in data/knowledge_connectors/<id>/ and indexed like a folder. The
        same root added again by the same user is the same source (its label and interval updated).
        """
        if self.connector_dir is None:
            raise ValueError(msg("Document connectors are not available"))
        remote = clean_remote(service, location, site, folder, label)
        key = {name: remote[name] for name in REMOTE_FIELDS if name != "label"}
        rows = self._db.query("SELECT * FROM knowledge_sources WHERE kind = ? AND user_id IS ?",
                              (SOURCE_CONNECTOR, user_id))
        existing = next((row for row in rows
                         if {k: v for k, v in self.connector_of(row).items() if k != "label"} == key), None)
        hours = max(0.25, float(refresh_hours)) if refresh_hours else None
        if existing is not None:
            source_id = existing["id"]
            with self._db.transaction() as conn:
                conn.execute("UPDATE knowledge_sources SET remote = ?, refresh_hours = COALESCE(?, refresh_hours) "
                             "WHERE id = ?", (json.dumps(remote), hours, source_id))
        else:
            source_id = new_id()
            mirror = (self.connector_dir / source_id).resolve()
            mirror.mkdir(parents=True, exist_ok=True)
            with self._db.transaction() as conn:
                conn.execute("INSERT INTO knowledge_sources (id, user_id, path, status, created_at, kind, remote, "
                             "refresh_hours) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                             (source_id, user_id, str(mirror), STATUS_WAITING, utc_now_iso(), SOURCE_CONNECTOR,
                              json.dumps(remote), hours))
        if collection_id and self.get_collection(collection_id, user_id):
            with self._db.transaction() as conn:
                conn.execute("INSERT OR IGNORE INTO knowledge_collection_sources (collection_id, source_id) "
                             "VALUES (?, ?)", (collection_id, source_id))
        return self._public_source(self._db.query("SELECT * FROM knowledge_sources WHERE id = ?", (source_id,))[0])

    @staticmethod
    def connector_of(source) -> dict[str, str]:
        """The remote of a connector source ({} when it is unreadable)."""
        raw = source["remote"] if "remote" in source.keys() else None
        try:
            remote = json.loads(raw) if isinstance(raw, str) else (raw or {})
        except (TypeError, ValueError):
            remote = {}
        return {name: str(remote.get(name) or "") for name in REMOTE_FIELDS} if isinstance(remote, dict) else {}

    def _ensure_mirror(self, source: dict[str, Any]) -> None:
        """A connector's mirror folder made again when it was deleted by hand (so the sync can refill it)."""
        if self.connector_dir is None:
            return
        mirror = Path(source["path"]).resolve()
        if mirror.parent == self.connector_dir.resolve():
            mirror.mkdir(parents=True, exist_ok=True)

    async def _sync_connector(self, source: dict[str, Any]) -> str | None:
        """Mirror of a connector source brought up to date; returns a JSON notice when something was left out."""
        remote = self.connector_of(source)
        label = SERVICES.get(remote.get("service", ""), remote.get("service", "") or "?")
        if self.connector_syncer is None:
            return _notice(mark("Document connectors are not available"))
        limits = SyncLimits.from_options(self.options)
        try:
            stats = await self.connector_syncer.sync(remote, Path(source["path"]), limits, user_id=source["user_id"])
        except Exception as exc:                # off, no credential, refused, offline: index what is there
            logger.info("Connector source %s not synchronised: %s", source["id"], exc)
            return _notice(mark("The documents of {service} could not be read: {error}"), service=label,
                           error=str(exc)[:300])
        logger.info("Connector mirror %s updated: %s", source["id"],
                    {k: v for k, v in stats.items() if k != "skipped"})
        if stats.get("too_large"):
            names = ", ".join(name for name, _ in stats.get("skipped", [])[:3])
            return _notice(mark("{count} files of {service} were not copied: each is larger than {limit} MB ({names})"),
                           count=stats["too_large"], service=label, limit=limits.max_file_bytes // MB, names=names)
        if stats.get("deferred") or stats.get("over_limit"):
            return _notice(mark("{count} files of {service} wait for the next update (limits of one update reached)"),
                           count=int(stats.get("deferred", 0)) + int(stats.get("over_limit", 0)), service=label)
        if stats.get("failed"):
            return _notice(mark("{count} files of {service} could not be downloaded"), count=stats["failed"],
                           service=label)
        return None

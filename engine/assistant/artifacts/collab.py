"""
The owner's settings of an artifact outside its versions (migration step 17), and the copy any viewer may save:

  folder          one optional folder name per artifact ("" = none): the artifacts page filters by it
  shared_version  the version the share link shows (None = always the latest): GET /a/<id>/@<token>/ serves it and
                  no other version (serving: routes/files/artifacts.py)
  embed           the share link may be framed by the sites the owner NAMES (off by default; owner's rule, 2026-11-16:
                  never any site): only the artifacts origin's share-link page, still in its opaque sandbox; with no
                  site named embedding is off (the usual frame-ancestors: CarlEgid's interface only; migration step 19
                  switched off the embeds saved without sites)
  copy            "Save a copy": the files of the version the viewer sees, in a NEW artifact of his own (version 1,
                  author user, label "Copy of ..."); the declarations and the files of the asset store that version
                  names come along (their addresses now the copy's own); the owner's permissions, the database, the
                  comments and the other files of the asset store do not

    settings = ArtifactSettings(store)
    settings.set_folder(artifact_id, "Clienti")
    settings.set_link(artifact_id, shared_version=3, embed=True, embed_origins=["https://example.org"])
    settings.folders(user_id)                       # [{name, count}] of the user's own artifacts
    settings.copy(record, version, user_id, title)  # the new record
"""

from __future__ import annotations

import json
import re
import shutil
from typing import Any

from engine.assistant.artifacts.store import (MAX_TITLE_CHARS, ArtifactInvalid, ArtifactNotFound, ArtifactStore,
                                              is_text, not_found)
from engine.core.i18n import msg
from engine.core.ids import new_id, utc_now_iso

MAX_FOLDER_CHARS = 80
MAX_EMBED_ORIGINS = 10
ORIGIN = re.compile(r"^https?://[A-Za-z0-9.-]{1,253}(?::\d{1,5})?$|^https?://\[[0-9A-Fa-f:.]{2,45}\](?::\d{1,5})?$")


def clean_folder(name: Any) -> str:
    text = " ".join(str(name or "").replace("/", " ").split())
    return text[:MAX_FOLDER_CHARS]


def clean_origins(origins: Any) -> list[str]:
    """Sites allowed to frame the share link: scheme://host[:port] each, at most MAX_EMBED_ORIGINS."""
    if origins in (None, ""):
        return []
    if isinstance(origins, str):
        origins = re.split(r"[\s,]+", origins)
    if not isinstance(origins, list):
        raise ArtifactInvalid(msg("The sites allowed to embed it are a list of addresses"))
    found: list[str] = []
    for value in origins:
        text = str(value or "").strip().rstrip("/")
        if not text:
            continue
        if not ORIGIN.match(text):
            raise ArtifactInvalid(msg("Not a site address (https://name[:port]): {value}", value=text[:80]))
        if text.lower() not in found:
            found.append(text.lower())
    if len(found) > MAX_EMBED_ORIGINS:
        raise ArtifactInvalid(msg("At most {count} sites may embed it", count=MAX_EMBED_ORIGINS))
    return found


def embed_origins(record: dict) -> list[str]:
    try:
        value = json.loads(record.get("embed_origins") or "[]")
    except ValueError:
        return []
    return [str(origin) for origin in value if isinstance(origin, str)] if isinstance(value, list) else []


def embedding(record: dict) -> bool:
    """True when the share link may be framed by other sites: turned on AND at least one site named."""
    return bool(record.get("embed")) and bool(embed_origins(record))


def frame_ancestors(record: dict, interface: str | None) -> str | None:
    """The frame-ancestors of a share-link page embedded by the sites the owner named (None: the usual rule, also
    when embedding is on with no site: never any site)."""
    if not embedding(record):
        return None
    return " ".join(([interface] if interface else ["'self'"]) + embed_origins(record))


class ArtifactSettings:
    def __init__(self, store: ArtifactStore):
        self.store = store
        self._db = store._db

    def _update(self, artifact_id: str, **columns: Any) -> dict[str, Any]:
        if self.store.get(artifact_id) is None:
            raise not_found()
        names = ", ".join(f"{name} = ?" for name in columns)
        with self._db.transaction() as conn:
            conn.execute(f"UPDATE artifacts SET {names} WHERE id = ?", (*columns.values(), artifact_id))
        return self.store.get(artifact_id) or {}

    def set_folder(self, artifact_id: str, folder: Any) -> dict[str, Any]:
        return self._update(artifact_id, folder=clean_folder(folder))

    def set_link(self, artifact_id: str, shared_version: Any = ..., embed: Any = ...,
                 origins: Any = ...) -> dict[str, Any]:
        """Only what is given changes. shared_version None / 0 = always the latest."""
        record = self.store.get(artifact_id) or _raise(not_found())
        columns: dict[str, Any] = {}
        if shared_version is not ...:
            number = int(shared_version or 0)
            if number:
                self.store.manifest(artifact_id, number)          # ArtifactNotFound for a version that is not there
            columns["shared_version"] = number or None
        listed = clean_origins(origins) if origins is not ... else embed_origins(record)
        if origins is not ...:
            columns["embed_origins"] = json.dumps(listed) if listed else None
        if embed is not ...:
            if embed and not listed:
                raise ArtifactInvalid(msg("Name at least one site allowed to embed it"))
            columns["embed"] = 1 if embed else 0
        elif origins is not ... and not listed:
            columns["embed"] = 0                          # its last site removed: embedding off
        return self._update(record["id"], **columns) if columns else record

    def folders(self, user_id: str | None) -> list[dict[str, Any]]:
        rows = self._db.query("SELECT folder, COUNT(*) AS n FROM artifacts WHERE user_id IS ? AND folder != '' GROUP BY "
                              "folder ORDER BY folder COLLATE NOCASE", (user_id,))
        return [{"name": row["folder"], "count": int(row["n"])} for row in rows]

    def copy(self, record: dict, version: int, user_id: str | None, title: str = "") -> dict[str, Any]:
        """A new artifact of `user_id` with the files of `record`'s `version` (blobs copied, nothing rendered again) and
        the files of the asset store they name, under the copy's own addresses."""
        manifest = self.store.manifest(record["id"], int(version))
        new, now = new_id(), utc_now_iso()
        name = " ".join(str(title or msg("Copy of {title}", title=record["title"])).split())[:MAX_TITLE_CHARS]
        target = self.store._folder(new)                  # its home's media folder (media_home)
        try:
            files = {path: self.store.read_blob(record["id"], entry["sha256"], entry["size"])
                     for path, entry in manifest.items()}
            assets = self._copy_assets(record["id"], new, files, manifest)
            for path, data in files.items():
                manifest[path] = {**manifest[path], "sha256": self.store._write_blob(new, data), "size": len(data)}
            with self._db.transaction() as conn:
                conn.execute(
                    "INSERT INTO artifacts (id, user_id, title, description, icon, kind, visibility, share_token, "
                    "current_version, created_at, updated_at, conversation_id, capabilities) VALUES "
                    "(?, ?, ?, ?, ?, ?, 'private', NULL, 1, ?, ?, NULL, ?)",
                    (new, user_id, name or "Artifact", record["description"], record["icon"], record["kind"], now, now,
                     json.dumps(record["capabilities"], ensure_ascii=False) if record.get("capabilities") else None))
                conn.executemany("INSERT INTO artifact_assets (id, artifact_id, user_id, name, type, size, sha256, "
                                 "created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                                 [(asset["id"], new, user_id, asset["name"], asset["type"], asset["size"],
                                   asset["sha256"], now) for asset in assets])
                self.store._insert_version(conn, new, 1, now, "user", name, manifest, user_id)
        except Exception:
            shutil.rmtree(target, ignore_errors=True)
            raise
        return self.store.get(new) or {}

    def _copy_assets(self, old: str, new: str, files: dict[str, bytes], manifest: dict) -> list[dict[str, Any]]:
        """The blobs of the `old` artifact's assets that `files` name, copied into `new` under new ids, and those names
        changed in `files`: an address (/a/<old>/_assets/<id>, with a key or not) and an id alone (a voice studio's
        audio). An asset no file names stays behind: it may be another version's, or a form's received upload."""
        texts = [path for path in files if is_text(manifest[path]["type"])]
        copied = []
        for asset in self.store.assets(old):
            name = asset["id"].encode("ascii")
            named = [path for path in texts if name in files[path]]
            if not named:
                continue
            try:
                self.store._write_blob(new, self.store.read_blob(old, asset["sha256"], asset["size"]))
            except ArtifactNotFound:                         # its bytes are gone: the page shows it missing, as before
                continue
            copied.append({**asset, "id": new_id()})
            address = re.compile(rb"/a/" + re.escape(old.encode("ascii")) + rb"/(?:@[^/\s\"'<>]{1,200}/)?_assets/" + name)
            ours = copied[-1]["id"].encode("ascii")
            for path in named:
                files[path] = address.sub(b"/a/" + new.encode("ascii") + b"/_assets/" + ours, files[path]).replace(name, ours)
        return copied


def _raise(error: Exception):
    raise error

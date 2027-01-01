"""
The artifacts store (docs/ARTIFACTS.md §1): migration steps 14 / 17 and the files on disk. Tables: artifacts (owner,
title, kind, visibility, share token, current version, capabilities, folder, link), artifact_versions (immutable:
author, label, manifest {path: {sha256, size, type}}), artifact_pins, artifact_assets (outside the versions); blobs in
<data_dir>/artifacts/<id>/blobs/<sha256> (an unchanged file costs nothing).

A path inside a version is only ever looked up in its manifest: no file name from outside reaches the disk, and a blob
is opened without following a symbolic link. Limits: limits.py. The share token never leaves service.py's owner calls.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from engine.assistant.artifacts.limits import (  # noqa: F401  (re-exported: callers import them from store)
    KINDS, DEFAULT_KIND, PRIVATE, SHARED, VISIBILITIES, AUTHORS, CAPABILITIES, ENTRY_HTML, ENTRY_MARKDOWN,
    RUNTIME_TABLES, MAX_TEXT_FILE_BYTES, MAX_BINARY_FILE_BYTES, MAX_FILES_PER_PUBLISH, MAX_FILES_PER_VERSION,
    MAX_VERSION_BYTES, MAX_ASSETS, MAX_ASSETS_BYTES, MAX_PATH_CHARS, MAX_TITLE_CHARS, MAX_DESCRIPTION_CHARS,
    MAX_ICON_CHARS, MAX_LABEL_CHARS, MAX_CAPABILITIES_CHARS, MAX_LISTED, VIEW_KEY_SECONDS, RESERVED_FIRST_SEGMENTS,
    VIEW_KEY_STEP_SECONDS, TEXT_TYPES, BINARY_TYPES, TEXT_MIME, BINARY_MIME, ASSET_MIME_PREFIXES, spelled)
from engine.assistant.artifacts import live_versions
from engine.core.i18n import msg
from engine.core.ids import is_valid_id, new_id, utc_now_iso
from engine.storage import media_home
from engine.storage.database import Database

_SEGMENT = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._ ()+-]{0,127}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


# --------------------------------------------------------------------------- #
# Errors (the routes map .status to the HTTP code, the tools show .message)
# --------------------------------------------------------------------------- #

class ArtifactError(Exception):
    status = 400

    def __init__(self, message: Any, **extra: Any):
        super().__init__(str(message))
        self.message, self.extra = message, extra


class ArtifactNotFound(ArtifactError):
    status = 404


class ArtifactInvalid(ArtifactError):
    status = 400


class ArtifactTooLarge(ArtifactError):
    status = 413


class ArtifactConflict(ArtifactError):
    status = 409


def not_found() -> ArtifactNotFound:
    return ArtifactNotFound(msg("AppliCE not found"))


# --------------------------------------------------------------------------- #
# Validation of what comes from outside
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class FileChange:
    path: str
    data: bytes | None              # None = remove the file
    type: str = ""


def clean_path(path: Any) -> str:
    """A relative path inside an artifact, or ArtifactInvalid: no '..', no absolute path, no hidden or reserved name."""
    text = str(path or "").strip()
    segments = text.split("/")
    if (not text or len(text) > MAX_PATH_CHARS or "\\" in text or "\x00" in text
            or any(not _SEGMENT.match(part) or part.endswith((" ", ".")) for part in segments)
            or segments[0] in RESERVED_FIRST_SEGMENTS):
        raise ArtifactInvalid(msg("Invalid file path in the AppliCE: {path}", path=text[:80]))
    return text


def content_type(path: str, given: str | None = None) -> str:
    """The served type of a file: a given type when it is one CarlEgid serves, else the extension's."""
    given = str(given or "").split(";")[0].strip().lower()
    if given in TEXT_MIME or given in BINARY_MIME:
        return given
    suffix = os.path.splitext(path)[1].lower()
    found = TEXT_TYPES.get(suffix) or BINARY_TYPES.get(suffix)
    if not found and path.startswith("snippet.") and suffix:     # the code kind's source: any language, as text
        found = "text/plain"
    if not found:
        raise ArtifactInvalid(msg("This kind of file cannot be part of an AppliCE: {path}", path=path[:80]))
    return found


def is_text(mime: str) -> bool:
    return mime in TEXT_MIME


def file_changes(files: Any, allow_remove: bool = True) -> list[FileChange]:
    """[{path, content | base64, type}] as changes; an entry with neither content nor base64 removes its file."""
    if files is None:
        return []
    if not isinstance(files, list):
        raise ArtifactInvalid(msg("files must be a list of objects with path, content or base64, and type"))
    if len(files) > MAX_FILES_PER_PUBLISH:
        raise ArtifactTooLarge(msg("At most {count} files per publish", count=MAX_FILES_PER_PUBLISH))
    changes, seen = [], set()
    for entry in files:
        if not isinstance(entry, dict):
            raise ArtifactInvalid(msg("files must be a list of objects with path, content or base64, and type"))
        path = clean_path(entry.get("path"))
        if path in seen:
            raise ArtifactInvalid(msg("The same file is given twice: {path}", path=path[:80]))
        seen.add(path)
        content, encoded = entry.get("content"), entry.get("base64")
        if content is None and encoded is None:
            if not allow_remove:
                raise ArtifactInvalid(msg("The file has no content: {path}", path=path[:80]))
            changes.append(FileChange(path, None))
            continue
        if encoded is not None:
            try:
                data = base64.b64decode(str(encoded), validate=True)
            except (binascii.Error, ValueError):
                raise ArtifactInvalid(msg("The file is not valid base64: {path}", path=path[:80])) from None
        else:
            data = str(content).encode("utf-8")
        mime = content_type(path, entry.get("type"))
        limit = MAX_TEXT_FILE_BYTES if is_text(mime) else MAX_BINARY_FILE_BYTES
        if len(data) > limit:
            raise ArtifactTooLarge(msg("The file is too large for an AppliCE: {path}", path=path[:80]))
        changes.append(FileChange(path, data, mime))
    return changes


def clean_kind(kind: Any) -> str:
    value = str(kind or DEFAULT_KIND).strip().lower()
    if value not in KINDS:
        raise ArtifactInvalid(msg("Unknown kind: {kind}", kind=value[:40]))
    return value


def clean_capabilities(capabilities: Any) -> dict[str, Any]:
    """The declared capabilities {name: true | config}; only the names of §4."""
    if not capabilities:
        return {}
    if isinstance(capabilities, list):
        capabilities = {str(name): True for name in capabilities}
    if not isinstance(capabilities, dict):
        raise ArtifactInvalid(msg("capabilities must be an object of names and settings"))
    unknown = sorted(set(capabilities) - set(CAPABILITIES))
    if unknown:
        raise ArtifactInvalid(msg("Unknown capability: {name}", name=", ".join(unknown)[:80]))
    declared = {name: value for name, value in capabilities.items() if value not in (None, False)}
    if len(json.dumps(declared, ensure_ascii=False, default=str)) > MAX_CAPABILITIES_CHARS:
        raise ArtifactTooLarge(msg("The capabilities declaration is too large"))
    return declared


def entry_path(kind: str, manifest: dict) -> str | None:
    """The entry file of a version: index.html (a kind renders it from its sources at each publish); a document
    stored without one falls back to its index.md."""
    if ENTRY_HTML in manifest:
        return ENTRY_HTML
    return ENTRY_MARKDOWN if kind == "document" and ENTRY_MARKDOWN in manifest else None


def _text(value: Any, limit: int) -> str:
    return spelled(" ".join(str(value or "").split())[:limit])


# --------------------------------------------------------------------------- #
# The store
# --------------------------------------------------------------------------- #

def _record(row) -> dict[str, Any]:
    record = {key: spelled(row[key]) if key in ("title", "description") else row[key] for key in row.keys()}
    try:
        record["capabilities"] = json.loads(record["capabilities"]) if record["capabilities"] else {}
    except ValueError:
        record["capabilities"] = {}
    return record


class ArtifactStore:
    """The artifact tables of the main database and their files under `root` (<data_dir>/artifacts)."""

    def __init__(self, database: Database, root: Path):
        self._db, self.database, self.root = database, database, Path(root)
        self._key: bytes | None = None

    # ----- records -------------------------------------------------------- #

    def get(self, artifact_id: str) -> dict[str, Any] | None:
        if not is_valid_id(artifact_id):
            return None
        rows = self._db.query("SELECT * FROM artifacts WHERE id = ?", (artifact_id,))
        return _record(rows[0]) if rows else None

    def list(self, user_id: str | None, scope: str = "mine", kind: str | None = None, query: str | None = None,
             pinned: bool | None = None, limit: int = MAX_LISTED, conversation: str | None = None,
             folder: str | None = None) -> list[dict[str, Any]]:
        """The user's artifacts, pinned first, then the most recently updated. scope: mine | all (every one of the
        user's) or shared (those of the user that are shared); conversation: only those that chat created; folder:
        only that folder ("" = those in no folder, None = any)."""
        sql = ("SELECT a.*, p.pinned_at FROM artifacts a LEFT JOIN artifact_pins p ON p.artifact_id = a.id AND "
               "p.user_id = ? WHERE a.user_id IS ?")
        params: list[Any] = [user_id or "", user_id]
        if scope == "shared":
            sql += " AND a.visibility = 'shared'"
        if kind:
            sql, params = sql + " AND a.kind = ?", [*params, clean_kind(kind)]
        if conversation:
            sql, params = sql + " AND a.conversation_id = ?", [*params, str(conversation)[:100]]
        if folder is not None:
            sql, params = sql + " AND a.folder = ?", [*params, _text(folder, MAX_TITLE_CHARS)]
        if query:
            pattern = "%" + re.sub(r"([\\%_])", r"\\\1", str(query).strip()[:100]) + "%"
            sql += " AND (a.title LIKE ? ESCAPE '\\' OR a.description LIKE ? ESCAPE '\\')"
            params += [pattern, pattern]
        if pinned is not None:
            sql += " AND p.pinned_at IS NOT NULL" if pinned else " AND p.pinned_at IS NULL"
        sql += " ORDER BY p.pinned_at IS NULL, a.updated_at DESC, a.rowid DESC LIMIT ?"
        params.append(max(1, min(int(limit), MAX_LISTED)))
        records = []
        for row in self._db.query(sql, tuple(params)):
            record = _record(row)
            record["pinned"] = record.pop("pinned_at") is not None
            records.append(record)
        return records

    def is_pinned(self, artifact_id: str, user_id: str | None) -> bool:
        return bool(self._db.query("SELECT 1 FROM artifact_pins WHERE artifact_id = ? AND user_id = ?",
                                   (artifact_id, user_id or "")))

    def pin(self, artifact_id: str, user_id: str | None, pinned: bool = True) -> None:
        with self._db.transaction() as conn:
            if pinned:
                conn.execute("INSERT OR IGNORE INTO artifact_pins (user_id, artifact_id, pinned_at) VALUES (?, ?, ?)",
                             (user_id or "", artifact_id, utc_now_iso()))
            else:
                conn.execute("DELETE FROM artifact_pins WHERE user_id = ? AND artifact_id = ?", (user_id or "", artifact_id))

    def update_details(self, artifact_id: str, title: str | None = None, description: str | None = None,
                       icon: str | None = None) -> dict[str, Any]:
        """Title, description or icon changed without a new version."""
        record = self.get(artifact_id) or _raise(not_found())
        with self._db.transaction() as conn:
            conn.execute("UPDATE artifacts SET title = ?, description = ?, icon = ?, updated_at = ? WHERE id = ?",
                         (_text(title, MAX_TITLE_CHARS) or record["title"] if title is not None else record["title"],
                          _text(description, MAX_DESCRIPTION_CHARS) if description is not None else record["description"],
                          _text(icon, MAX_ICON_CHARS) if icon is not None else record["icon"], utc_now_iso(), artifact_id))
        return self.get(artifact_id) or {}

    def share(self, artifact_id: str, visibility: str, rotate: bool = False) -> dict[str, Any]:
        """shared: a share token (a new one when rotating: the old link stops working); private: no token at all."""
        if visibility not in VISIBILITIES:
            raise ArtifactInvalid(msg("Unknown visibility: {visibility}", visibility=str(visibility)[:20]))
        record = self.get(artifact_id) or _raise(not_found())
        token = None
        if visibility == SHARED:
            token = record["share_token"] if record["share_token"] and not rotate else secrets.token_urlsafe(24)
        with self._db.transaction() as conn:
            conn.execute("UPDATE artifacts SET visibility = ?, share_token = ?, updated_at = ? WHERE id = ?",
                         (visibility, token, utc_now_iso(), artifact_id))
        return self.get(artifact_id) or {}

    def delete(self, artifact_id: str) -> bool:
        """Permanent: the rows and every file of the artifact."""
        if self.get(artifact_id) is None:
            return False
        with self._db.transaction() as conn:
            for table in ("artifact_pins", "artifact_versions", "artifact_assets", *RUNTIME_TABLES):
                conn.execute(f"DELETE FROM {table} WHERE artifact_id = ?", (artifact_id,))
            conn.execute("DELETE FROM artifacts WHERE id = ?", (artifact_id,))
        shutil.rmtree(self._folder(artifact_id), ignore_errors=True)
        live_versions.announce_deleted(artifact_id)       # the viewers still open (live_versions.py)
        return True

    def delete_user(self, user_id: str) -> int:
        """Every artifact of a deleted account, and its pins of the others' artifacts."""
        ids = [row["id"] for row in self._db.query("SELECT id FROM artifacts WHERE user_id = ?", (user_id,))]
        for artifact_id in ids:
            self.delete(artifact_id)
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM artifact_pins WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM artifact_members WHERE user_id = ?", (user_id,))
        return len(ids)

    # ----- versions ------------------------------------------------------- #

    def create(self, user_id: str | None, title: str, files: list[FileChange], kind: str = DEFAULT_KIND,
               description: str = "", icon: str = "", capabilities: Any = None, conversation_id: str | None = None,
               author: str = "assistant", label: str = "", author_id: str | None = None) -> dict[str, Any]:
        kind, declared = clean_kind(kind), clean_capabilities(capabilities)
        artifact_id, now = new_id(), utc_now_iso()
        with media_home.working_on(conversation_id):            # its files: in its chat's home's media folder
            manifest = self._apply(artifact_id, {}, files, kind, _text(title, MAX_TITLE_CHARS), user_id)
        try:
            with self._db.transaction() as conn:
                conn.execute(
                    "INSERT INTO artifacts (id, user_id, title, description, icon, kind, visibility, share_token, "
                    "current_version, created_at, updated_at, conversation_id, capabilities) VALUES "
                    "(?, ?, ?, ?, ?, ?, 'private', NULL, 1, ?, ?, ?, ?)",
                    (artifact_id, user_id, _text(title, MAX_TITLE_CHARS) or "Artifact",
                     _text(description, MAX_DESCRIPTION_CHARS), _text(icon, MAX_ICON_CHARS), kind, now, now,
                     conversation_id if is_valid_id(conversation_id) else None,
                     json.dumps(declared, ensure_ascii=False) if declared else None))
                self._insert_version(conn, artifact_id, 1, now, author, label, manifest, author_id or user_id)
        except Exception:
            shutil.rmtree(self._folder(artifact_id), ignore_errors=True)
            raise
        return self.get(artifact_id) or {}

    def publish(self, artifact_id: str, files: list[FileChange], author: str = "assistant", label: str = "",
                base_version: int | None = None, force: bool = False, title: str | None = None,
                description: str | None = None, capabilities: Any = None,
                author_id: str | None = None) -> dict[str, Any]:
        """A new version: the current files with `files` added, replaced or removed. Refused (ArtifactConflict, with
        the current version) when based on an older version, unless force."""
        record = self.get(artifact_id) or _raise(not_found())
        current = int(record["current_version"])
        if base_version is not None and int(base_version) != current and not force:
            raise ArtifactConflict(msg("It changed meanwhile: version {version} is the current one", version=current),
                                   current_version=current)
        manifest = self._apply(artifact_id, self.manifest(artifact_id, current), files, record["kind"],
                               _text(title, MAX_TITLE_CHARS) if title else record["title"], record.get("user_id"))
        return self._commit(record, manifest, author, label, title, description, capabilities, author_id)

    def restore(self, artifact_id: str, version: int, author: str = "user",
                author_id: str | None = None) -> dict[str, Any]:
        """A new version with the files of an older one."""
        record = self.get(artifact_id) or _raise(not_found())
        manifest = self.manifest(artifact_id, int(version))
        label = str(msg("Restored from version {version}", version=int(version)))
        return self._commit(record, manifest, author, label, None, None, None, author_id)

    def _commit(self, record: dict, manifest: dict, author: str, label: str, title: str | None,
                description: str | None, capabilities: Any, author_id: str | None = None) -> dict[str, Any]:
        current, now = int(record["current_version"]), utc_now_iso()
        declared = record["capabilities"] if capabilities is None else clean_capabilities(capabilities)
        with self._db.transaction() as conn:
            changed = conn.execute(
                "UPDATE artifacts SET current_version = ?, updated_at = ?, title = ?, description = ?, capabilities = ? "
                "WHERE id = ? AND current_version = ?",
                (current + 1, now, _text(title, MAX_TITLE_CHARS) or record["title"] if title is not None else record["title"],
                 _text(description, MAX_DESCRIPTION_CHARS) if description is not None else record["description"],
                 json.dumps(declared, ensure_ascii=False) if declared else None, record["id"], current)).rowcount
            if not changed:                  # another publish won the race
                raise ArtifactConflict(msg("It changed meanwhile: version {version} is the current one",
                                           version=current + 1), current_version=current + 1)
            self._insert_version(conn, record["id"], current + 1, now, author, label, manifest,
                                 author_id if author_id is not None else record["user_id"])
        live_versions.announce(record["id"], current + 1, author)   # the viewers already open (live_versions.py)
        return self.get(record["id"]) or {}

    @staticmethod
    def _insert_version(conn, artifact_id: str, version: int, now: str, author: str, label: str, manifest: dict,
                        author_id: str | None = None) -> None:
        if author not in AUTHORS:
            raise ArtifactInvalid(msg("Unknown author: {author}", author=str(author)[:20]))
        conn.execute("INSERT INTO artifact_versions (artifact_id, version, created_at, author, label, manifest, author_id) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?)", (artifact_id, version, now, author, _text(label, MAX_LABEL_CHARS),
                                                      json.dumps(manifest, ensure_ascii=False, sort_keys=True), author_id))

    def versions(self, artifact_id: str) -> list[dict[str, Any]]:
        """Newest first: number, time, author, label, file count and bytes."""
        found = []
        for row in self._db.query("SELECT * FROM artifact_versions WHERE artifact_id = ? ORDER BY version DESC",
                                  (artifact_id,)):
            manifest = json.loads(row["manifest"] or "{}")
            found.append({"version": row["version"], "created_at": row["created_at"], "author": row["author"],
                          "label": row["label"], "files": len(manifest), "author_id": row["author_id"],
                          "size": sum(int(entry["size"]) for entry in manifest.values())})
        return found

    def manifest(self, artifact_id: str, version: int) -> dict[str, dict[str, Any]]:
        rows = self._db.query("SELECT manifest FROM artifact_versions WHERE artifact_id = ? AND version = ?",
                              (artifact_id, int(version)))
        if not rows:
            raise ArtifactNotFound(msg("AppliCE version not found"))
        return json.loads(rows[0]["manifest"] or "{}")

    def _apply(self, artifact_id: str, manifest: dict, changes: list[FileChange], kind: str, title: str = "",
               user_id: str | None = None) -> dict:
        """The manifest with `changes` applied (and, for a kind, its rendered page), every limit checked first; then
        the new blobs written."""
        if len(changes) > MAX_FILES_PER_PUBLISH:
            raise ArtifactTooLarge(msg("At most {count} files per publish", count=MAX_FILES_PER_PUBLISH))
        result = dict(manifest)
        for change in changes:
            if change.data is None:
                result.pop(change.path, None)
            else:
                result[change.path] = {"sha256": hashlib.sha256(change.data).hexdigest(), "size": len(change.data),
                                       "type": change.type}
        made = self._rendered(artifact_id, kind, title, result, changes, user_id)
        for change in made:
            if change.data is None:                  # a simple source the kind folded into its own file
                result.pop(change.path, None)
                continue
            result[change.path] = {"sha256": hashlib.sha256(change.data).hexdigest(), "size": len(change.data),
                                   "type": change.type}
        changes = changes + made
        if len(result) > MAX_FILES_PER_VERSION:
            raise ArtifactTooLarge(msg("At most {count} files in a version", count=MAX_FILES_PER_VERSION))
        if sum(int(entry["size"]) for entry in result.values()) > MAX_VERSION_BYTES:
            raise ArtifactTooLarge(msg("The AppliCE is too large (at most 256 MB per version)"))
        if entry_path(kind, result) is None:
            raise ArtifactInvalid(msg("The entry file is missing: {path}",
                                      path=ENTRY_MARKDOWN if kind == "document" else ENTRY_HTML))
        for change in changes:
            if change.data is not None:
                self._write_blob(artifact_id, change.data)
        return result

    def _rendered(self, artifact_id: str, kind: str, title: str, manifest: dict,
                  changes: list[FileChange], user_id: str | None = None) -> list[FileChange]:
        """The files a kind renders from the version's sources (engine/assistant/artifacts/rendering.py); a design
        system the sources import is read for the artifact's owner (design_systems.py)."""
        from engine.assistant.artifacts import rendering          # the kinds load only when an artifact is made
        from engine.assistant.artifacts.design_systems import tokens_for
        try:
            made = rendering.rendered_changes(kind, title, manifest, changes,
                lambda path, entry: self.read_blob(artifact_id, entry["sha256"], entry["size"]),
                systems=lambda system_id: tokens_for(self, user_id, system_id))
        except ValueError as error:
            raise ArtifactInvalid(msg("The {kind} was refused: {reasons}", kind=kind, reasons=str(error)[:300])) from None
        return [FileChange(path, data, content_type(path) if data is not None else "") for path, data in made]

    # ----- files on disk -------------------------------------------------- #

    def _folder(self, artifact_id: str) -> Path:
        if not is_valid_id(artifact_id):
            raise not_found()
        return media_home.unit_folder("artifacts", artifact_id, self.root)   # one of before stays whole at root/<id>

    def _blob_folder(self, artifact_id: str) -> Path:
        blobs = (folder := self._folder(artifact_id)) / "blobs"
        if folder.is_symlink() or blobs.is_symlink():
            raise ArtifactNotFound(msg("AppliCE file not found"))
        return blobs

    def _write_blob(self, artifact_id: str, data: bytes) -> str:
        sha = hashlib.sha256(data).hexdigest()
        folder = self._blob_folder(artifact_id)
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / sha
        if target.is_symlink():
            target.unlink()
        elif target.is_file() and target.stat().st_size == len(data):
            return sha                                   # content-addressed: already there
        temporary = folder / f".{sha}.{secrets.token_hex(4)}.tmp"
        temporary.write_bytes(data)
        os.replace(temporary, target)
        return sha

    def read_blob(self, artifact_id: str, sha: str, size: int) -> bytes:
        """The bytes of one blob: never through a symbolic link, and exactly the recorded size."""
        if not _SHA256.match(str(sha)):
            raise ArtifactNotFound(msg("AppliCE file not found"))
        path = self._blob_folder(artifact_id) / sha
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
        try:
            if path.is_symlink():
                raise OSError("symbolic link")
            descriptor = os.open(path, flags)
        except OSError:
            raise ArtifactNotFound(msg("AppliCE file not found")) from None
        with os.fdopen(descriptor, "rb") as handle:
            data = handle.read(int(size) + 1)
        if len(data) != int(size):
            raise ArtifactNotFound(msg("AppliCE file not found"))
        return data

    def read_file(self, artifact_id: str, version: int, path: str) -> tuple[bytes, str]:
        """(bytes, type) of a file of a version, looked up in its manifest only."""
        entry = self.manifest(artifact_id, version).get(path)
        if entry is None:
            raise ArtifactNotFound(msg("AppliCE file not found"))
        return self.read_blob(artifact_id, entry["sha256"], entry["size"]), entry["type"]

    # ----- assets --------------------------------------------------------- #

    def add_asset(self, artifact_id: str, user_id: str | None, name: str, data: bytes, mime: str) -> dict[str, Any]:
        """One file in the artifact's asset store (image, video, audio, PDF, font), outside the versions."""
        mime = str(mime or "").split(";")[0].strip().lower()
        if not mime.startswith(ASSET_MIME_PREFIXES) or mime == "image/svg+xml":
            raise ArtifactInvalid(msg("This kind of file cannot be an asset of an AppliCE"))
        if len(data) > MAX_BINARY_FILE_BYTES:
            raise ArtifactTooLarge(msg("The file is too large for an asset of an AppliCE"))
        if self.get(artifact_id) is None:
            raise not_found()
        count, total = self._db.query("SELECT COUNT(*), COALESCE(SUM(size), 0) FROM artifact_assets WHERE "
                                      "artifact_id = ?", (artifact_id,))[0]
        if count >= MAX_ASSETS or total + len(data) > MAX_ASSETS_BYTES:
            raise ArtifactTooLarge(msg("The asset store of the AppliCE is full"))
        sha, asset_id, now = self._write_blob(artifact_id, data), new_id(), utc_now_iso()
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO artifact_assets (id, artifact_id, user_id, name, type, size, sha256, created_at) "
                         "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (asset_id, artifact_id, user_id,
                                                             _text(name, MAX_TITLE_CHARS) or "file", mime, len(data),
                                                             sha, now))
        return self.asset(artifact_id, asset_id) or {}

    def asset(self, artifact_id: str, asset_id: str) -> dict[str, Any] | None:
        if not is_valid_id(asset_id):
            return None
        rows = self._db.query("SELECT * FROM artifact_assets WHERE artifact_id = ? AND id = ?", (artifact_id, asset_id))
        return {key: rows[0][key] for key in rows[0].keys()} if rows else None

    def assets(self, artifact_id: str) -> list[dict[str, Any]]:
        rows = self._db.query("SELECT * FROM artifact_assets WHERE artifact_id = ? ORDER BY created_at, rowid",
                              (artifact_id,))
        return [{key: row[key] for key in row.keys()} for row in rows]

    # ----- the owner's signed key ---------------------------------------- #

    def _secret(self) -> bytes:
        if self._key is None:
            path = self.root / ".view_key"
            self.root.mkdir(parents=True, exist_ok=True)
            data = path.read_bytes() if path.is_file() and not path.is_symlink() else b""
            if len(data) < 32:
                data = secrets.token_bytes(32)
                descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600)
                with os.fdopen(descriptor, "wb") as handle:
                    handle.write(data)
            self._key = data
        return self._key

    def _signature(self, record: dict, expires: int, member: str | None = None) -> str:
        subject = f"member:{member}" if member else (record["user_id"] or "")
        message = f"{record['id']}\n{subject}\n{expires}".encode()
        digest = hmac.new(self._secret(), message, hashlib.sha256).digest()
        return base64.urlsafe_b64encode(digest).decode().rstrip("=")[:32]

    def view_key(self, record: dict, now: float | None = None, member: str | None = None) -> str:
        """A key for the owner's page address, valid VIEW_KEY_SECONDS (up to one VIEW_KEY_STEP_SECONDS more):
        '<expiry>.<signature>'. The expiry is rounded up to the step, so every open within it gets the SAME address
        and the browser's cache serves the page's files again (docs/ARTIFACTS.md §2)."""
        start = (time.time() if now is None else now) + VIEW_KEY_SECONDS
        expires = int(-(-start // VIEW_KEY_STEP_SECONDS) * VIEW_KEY_STEP_SECONDS)
        if member:              # an account the artifact is shared with (members.py): '<expiry>.<user id>.<signature>'
            return f"{expires}.{member}.{self._signature(record, expires, member)}"
        return f"{expires}.{self._signature(record, expires)}"

    @staticmethod
    def is_share_key(record: dict, key: str | None) -> bool:
        """The key is the share token of a shared artifact (another account's link), not the owner's signed key."""
        token = record.get("share_token")
        return bool(key and token and record.get("visibility") == SHARED
                    and hmac.compare_digest(str(key).encode(), str(token).encode()))

    def key_matches(self, record: dict, key: str | None, now: float | None = None) -> bool:
        """The key opens the page: the share token of a shared artifact, a valid key of the owner's, or of an
        account it is still shared with."""
        key = str(key or "")
        if not key:
            return False
        return self.is_share_key(record, key) or self.is_owner_key(record, key, now) or \
            self.key_member(record, key, now) is not None

    def is_owner_key(self, record: dict, key: str | None, now: float | None = None) -> bool:
        expires, _, signature = str(key or "").partition(".")
        if not expires.isdigit() or "." in signature or int(expires) < (time.time() if now is None else now):
            return False
        return hmac.compare_digest(signature.encode(), self._signature(record, int(expires)).encode())

    def key_member(self, record: dict, key: str | None, now: float | None = None) -> str | None:
        """The account of a member's key while the artifact is still shared with it (a removed member's key stops)."""
        parts = str(key or "").split(".")
        if len(parts) != 3 or not parts[0].isdigit() or not is_valid_id(parts[1]) \
                or int(parts[0]) < (time.time() if now is None else now):
            return None
        if not hmac.compare_digest(parts[2].encode(), self._signature(record, int(parts[0]), parts[1]).encode()):
            return None
        found = self._db.query("SELECT 1 FROM artifact_members WHERE artifact_id = ? AND user_id = ?",
                               (record["id"], parts[1]))
        return parts[1] if found else None


def _raise(error: Exception):
    raise error

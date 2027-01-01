"""
File store: attachments uploaded by the user and files produced by the agent.

Every file lives in `data/files/<conversation_id>/` and is registered in the `files`
table, so the interface can download/show it through `/api/files/<id>`.
"""

from __future__ import annotations

import mimetypes
import os
import re
import shutil
from pathlib import Path
from typing import Any

from engine.core.ids import is_valid_id, new_id, utc_now_iso
from engine.storage import media_moves
from engine.storage.database import Database
from engine.storage.temporary_chat import chat_folder

# Common extensions not always present in the system mimetypes database
mimetypes.add_type("image/webp", ".webp")
mimetypes.add_type("video/webm", ".webm")
mimetypes.add_type("audio/ogg", ".ogg")
for _suffix in (".mid", ".midi", ".kar", ".rmi"):    # one MIDI type (the system may say audio/sp-midi or nothing)
    mimetypes.add_type("audio/midi", _suffix)
# Photo formats (engine/formats/photos): always image/*, so an upload is an image attachment shown through its preview
from engine.core.media_types import PHOTO_MIME_TYPES  # noqa: E402

for _suffix, _mime in PHOTO_MIME_TYPES.items():
    mimetypes.add_type(_mime, _suffix)


# ---------------------------------------------------------------------------
# Utilities
# ---------------------------------------------------------------------------

def guess_kind(mime: str | None) -> str:
    """Category of the file used by the interface to choose how to show it."""
    if not mime:
        return "file"
    major = mime.split("/")[0]
    if major in {"image", "video", "audio", "text"}:
        return major
    return "file"


def safe_filename(name: str) -> str:
    """Removes problematic characters from the file name, keeping the extension."""
    name = Path(name).name or "file"
    # No names made only of dots ('.', '..') and no hidden names
    return re.sub(r"[^\w.\- ]+", "_", name).strip().lstrip(".") or "file"


def _row_to_info(row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "conversation_id": row["conversation_id"],
        "name": row["name"],
        "path": media_moves.current(row["path"]),     # a file the media migration moved: where it is now
        "mime": row["mime"],
        "kind": row["kind"],
        "origin": row["origin"],
        "description": row["description"],
        "url": f"/api/files/{row['id']}",
        "created_at": row["created_at"],
    }


class FileStore:
    """Registers, copies and retrieves the files associated with the chats."""

    def __init__(self, database: Database, files_dir: Path):
        self._db = database
        self._files_dir = files_dir

    def conversation_dir(self, conversation_id: str) -> Path:
        directory = chat_folder(self._files_dir, conversation_id, "files")   # a temporary chat's: TEMPORARY_CHAT
        directory.mkdir(parents=True, exist_ok=True)
        return directory

    def _unique_path(self, directory: Path, name: str) -> Path:
        """A free name in the folder: name.ext, then name__1.ext, name__2.ext... (the whole original stem is kept)."""
        first = directory / safe_filename(name)
        candidate, counter = first, 1
        while os.path.lexists(candidate):
            candidate = directory / f"{first.stem}__{counter}{first.suffix}"
            counter += 1
        return candidate

    def _reserve_path(self, directory: Path, name: str) -> Path:
        """
        Like _unique_path, but the name is taken at once (an empty file created exclusively): two uploads of the same
        name at the same moment never pick the same path, so one never overwrites the other.
        """
        while True:
            candidate = self._unique_path(directory, name)
            try:
                with open(candidate, "xb"):
                    return candidate
            except FileExistsError:
                continue                                  # taken in the meantime: the next free name

    # ------------------------------------------------------------------ #
    # Registration
    # ------------------------------------------------------------------ #

    def save_unregistered(self, directory: Path, name: str, data: bytes) -> Path:
        """Saves bytes under a free, safe name in `directory` without a row in `files` (a file that a feature of its
        own keeps and serves with its own access check, e.g. a team channel's attachment): the path written."""
        directory.mkdir(parents=True, exist_ok=True)
        target = self._reserve_path(directory, name)
        try:
            target.write_bytes(data)
        except BaseException:
            target.unlink(missing_ok=True)                # only the name reserved just above
            raise
        return target

    def save_bytes(self, conversation_id: str, name: str, data: bytes, origin: str = "upload") -> dict[str, Any]:
        """Saves binary content (e.g. an upload from the interface)."""
        target = self._reserve_path(self.conversation_dir(conversation_id), name)
        try:
            target.write_bytes(data)
        except BaseException:
            target.unlink(missing_ok=True)                # only the name reserved just above (e.g. the disk is full)
            raise
        return self.register(conversation_id, target, origin=origin)

    def import_file(self, conversation_id: str, source: Path, origin: str = "generated", name: str | None = None) -> dict[str, Any]:
        """Copies an existing file (e.g. produced by ComfyUI or by a script) into the folder of the chat."""
        source = Path(source)
        conv_dir = self.conversation_dir(conversation_id)
        if source.resolve().parent == conv_dir.resolve():
            return self.register(conversation_id, source, origin=origin)
        target = self._reserve_path(conv_dir, name or source.name)
        try:
            shutil.copy2(source, target)
        except BaseException:
            target.unlink(missing_ok=True)                # only the empty name reserved just above
            raise
        return self.register(conversation_id, target, origin=origin)

    def register(self, conversation_id: str | None, path: Path, origin: str = "generated", description: str | None = None) -> dict[str, Any]:
        """Registers a file already on disk without copying it."""
        # The same file may appear in different chats: one registration per chat
        existing = self._db.query("SELECT * FROM files WHERE path = ? AND conversation_id IS ?", (str(path), conversation_id))
        if existing:
            return _row_to_info(existing[0])
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        file_id = new_id()
        with self._db.transaction() as conn:
            conn.execute(
                """INSERT INTO files (id, conversation_id, name, path, mime, kind, origin, description, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (file_id, conversation_id, path.name, str(path), mime, guess_kind(mime), origin, description, utc_now_iso()),
            )
        return self.get(file_id)

    # ------------------------------------------------------------------ #
    # Reading / updating
    # ------------------------------------------------------------------ #

    def get(self, file_id: str) -> dict[str, Any] | None:
        rows = self._db.query("SELECT * FROM files WHERE id = ?", (file_id,))
        return _row_to_info(rows[0]) if rows else None

    def get_by_path(self, path: str, user_id: str | None = None, *, any_user: bool = True) -> dict[str, Any] | None:
        """The file's row; any_user=False: the row of a chat of `user_id` (a path registered in two users' chats
        gave the other user an arbitrary first row, and a 404)."""
        if any_user:
            rows = self._db.query("SELECT * FROM files WHERE path = ?", (path,))
        else:
            rows = self._db.query("SELECT f.* FROM files f JOIN conversations c ON c.id = f.conversation_id "
                                  "WHERE f.path = ? AND c.user_id IS ?", (path, user_id))
        return _row_to_info(rows[0]) if rows else None

    def set_description(self, file_id: str, description: str) -> None:
        with self._db.transaction() as conn:
            conn.execute("UPDATE files SET description = ? WHERE id = ?", (description, file_id))

    def delete_conversation_files(self, conversation_id: str) -> None:
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM files WHERE conversation_id = ?", (conversation_id,))
        shutil.rmtree(chat_folder(self._files_dir, conversation_id, "files"), ignore_errors=True)
        if is_valid_id(conversation_id):              # a chat of before media_home: its folder at the legacy place
            shutil.rmtree(self._files_dir / conversation_id, ignore_errors=True)

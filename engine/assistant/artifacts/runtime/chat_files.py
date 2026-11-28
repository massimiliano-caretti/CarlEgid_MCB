"""
The page reads a file the user attached to the artifact's chat (the `chat_files` capability), read-only: what a
chat assistant's artifacts do with window.fs.readFile("data.csv") (compat.py gives that name too).

  files(...)   [{name, type, size}] of the files uploaded to the chat that made the artifact (newest first)
  read(...)    {name, type, size, base64} of one of them, found by its name (or its file id)

Checks, in order: the artifact declared chat_files (403); the viewer is its owner, unless the declaration is
{"chat_files": {"viewers": true}} (403); the artifact was made in a chat that belongs to its owner (404); the file
is an upload of THAT chat, never of another one (404); at most MAX_FILE_BYTES (413). Nothing is ever written.
"""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

from engine.assistant.artifacts.runtime import CHAT_FILES
from engine.assistant.artifacts.runtime.access import Opened, RuntimeRefused, require
from engine.core.i18n import msg
from engine.storage.database import Database
from engine.storage.file_store import safe_filename

MAX_FILE_BYTES = 10 * 1024 * 1024        # one answer through the page's bridge (base64: a third larger)
MAX_LISTED = 200
MAX_NAME_CHARS = 255
UPLOAD = "upload"


def allowed(opened: Opened, declaration: Any) -> None:
    """RuntimeRefused unless chat_files is declared and this viewer may use it (the owner; others only when the
    declaration says {"viewers": true})."""
    require(opened, CHAT_FILES)
    viewers = isinstance(declaration, dict) and declaration.get("viewers") is True
    if not opened.viewer.is_owner and not viewers:
        raise RuntimeRefused(403, msg("Only the owner of the artifact can read the files of its chat"))


def _conversation(database: Database, opened: Opened) -> str:
    conversation = opened.artifact.get("conversation_id")
    rows = database.query("SELECT id FROM conversations WHERE id = ? AND user_id IS ?",
                          (conversation, opened.owner_id)) if conversation else []
    if not rows:
        raise RuntimeRefused(404, msg("This artifact was not made in a chat"))
    return str(rows[0]["id"])


def _rows(database: Database, conversation: str) -> list:
    return database.query("SELECT id, name, path, mime, created_at FROM files WHERE conversation_id = ? AND origin = ? "
                          "ORDER BY created_at DESC, rowid DESC LIMIT ?", (conversation, UPLOAD, MAX_LISTED))


def _size(path: str) -> int | None:
    try:
        return Path(path).stat().st_size
    except OSError:
        return None


def files(database: Database, opened: Opened, declaration: Any) -> list[dict[str, Any]]:
    allowed(opened, declaration)
    found = []
    for row in _rows(database, _conversation(database, opened)):
        size = _size(row["path"])
        if size is not None:
            found.append({"name": row["name"], "type": row["mime"], "size": size})
    return found


def read(database: Database, opened: Opened, declaration: Any, name: Any) -> dict[str, Any]:
    allowed(opened, declaration)
    wanted = str(name or "").strip()[:MAX_NAME_CHARS]
    if not wanted:
        raise RuntimeRefused(400, msg("The name of the file is missing"))
    conversation = _conversation(database, opened)
    candidates = {wanted, Path(wanted.replace("\\", "/")).name, safe_filename(wanted)}
    row = next((row for row in _rows(database, conversation) if row["name"] in candidates or row["id"] == wanted),
               None)
    size = _size(row["path"]) if row is not None else None
    if row is None or size is None:
        raise RuntimeRefused(404, msg("No file named {name} in this chat", name=wanted[:80]))
    if size > MAX_FILE_BYTES:
        raise RuntimeRefused(413, msg("File too large"))
    data = Path(row["path"]).read_bytes()[:MAX_FILE_BYTES + 1]
    if len(data) > MAX_FILE_BYTES:
        raise RuntimeRefused(413, msg("File too large"))
    return {"name": row["name"], "type": row["mime"], "size": len(data),
            "base64": base64.b64encode(data).decode("ascii")}

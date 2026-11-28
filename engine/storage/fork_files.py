"""
A forked chat's own copies of the attachments it carries over.

A fork copies the messages of the source chat up to a point (ConversationStore.fork_conversation). Their attachments
are files registered to the source chat (data/files/<source>/, engine/storage/file_store.py) and the source chat's
deletion removes them: so the fork gets its own copies, with new ids, in data/files/<fork>/, and its messages point at
them (the attachment dicts, and the "/api/files/<id>" links and file paths written in the texts).

  which files   the files registered to the SOURCE chat that the copied messages attach or link: never a file of
                another chat (the fork belongs to the same user as the source)
  size-aware    a file larger than the upload limit is hard-linked instead of copied (same data, no extra space;
                it survives the source's deletion); if that is impossible it stays shared with the source and is
                reported. The copies may take only a share of the free disk space (relative, so the rule is
                the same on any machine), otherwise the fork is refused
  atomic        the copies are written into the fork's fresh folder before the database rows; the rows (chat,
                messages, files) go in one transaction, and if anything fails the fresh folder is removed (it holds
                only the copies just made), so there is never a half fork

safety.fork_copies_attachments off = the fork's messages point at the source chat's files, as before.
"""

from __future__ import annotations

import json
import mimetypes
import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.core.i18n import msg
from engine.core.ids import new_id, utc_now_iso
from engine.storage.file_store import FileStore, _row_to_info, guess_kind

MAX_FREE_SPACE_SHARE = 0.5           # the copies may take at most this share of the free disk space
FILE_LINK = re.compile(r"/api/files/([A-Za-z0-9_-]{1,64})")


class ForkCopyError(RuntimeError):
    """The attachments cannot be copied (not enough disk space): nothing was created (the text is shown to the user)."""


@dataclass
class ForkFiles:
    """The copies made for a fork: the old file id -> new file info, the rows to insert, what stays shared."""
    folder: Path | None = None
    mapping: dict[str, dict[str, Any]] = field(default_factory=dict)
    rows: list[tuple] = field(default_factory=list)
    shared: list[str] = field(default_factory=list)

    def insert(self, conn) -> None:
        """Registers the copies (called inside the fork's transaction)."""
        conn.executemany("""INSERT INTO files (id, conversation_id, name, path, mime, kind, origin, description, created_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""", self.rows)

    def discard(self) -> None:
        """Removes the fork's fresh folder (only the copies just made) after a failure."""
        if self.folder is not None:
            shutil.rmtree(self.folder, ignore_errors=True)

    # -- messages ---------------------------------------------------------------------------------------------------

    def _text(self, text: str | None) -> str | None:
        if not text or not self.mapping:
            return text
        text = FILE_LINK.sub(lambda m: f"/api/files/{self.mapping[m.group(1)]['id']}" if m.group(1) in self.mapping
                             else m.group(0), text)
        for info in sorted(self.mapping.values(), key=lambda item: -len(item["_old_path"])):   # longest first
            text = text.replace(info["_old_path"], info["path"])
        return text

    def rewrite(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """The messages with the attachments, links and paths of the copied files pointing at the copies."""
        if not self.mapping:
            return messages
        rewritten = []
        for message in messages:
            attachments = []
            for attachment in message.get("attachments") or []:
                copy = self.mapping.get(attachment.get("id")) if isinstance(attachment, dict) else None
                if copy is not None:
                    attachment = {**attachment, **{key: copy[key] for key in
                                                   ("id", "conversation_id", "name", "path", "url", "created_at")}}
                attachments.append(attachment)
            rewritten.append({**message, "content": self._text(message.get("content")),
                              **({"attachments": attachments} if message.get("attachments") else {})})
        return rewritten


def referenced_ids(messages: list[dict[str, Any]]) -> list[str]:
    """The file ids the messages attach or link, in order of appearance, without repetitions."""
    found: dict[str, None] = {}
    for message in messages:
        for attachment in message.get("attachments") or []:
            if isinstance(attachment, dict) and attachment.get("id") and attachment.get("url"):
                found.setdefault(str(attachment["id"]), None)
        for text in (message.get("content"), json.dumps(message.get("tool_calls") or "")):
            for match in FILE_LINK.finditer(text or ""):
                found.setdefault(match.group(1), None)
    return list(found)


def _free_bytes(folder: Path) -> int:
    """The free space of the disk the folder is (or will be) on: its nearest existing parent's (never created)."""
    folder = Path(folder)
    while not folder.exists() and folder.parent != folder:
        folder = folder.parent
    return shutil.disk_usage(folder).free


def copy_attachments(files: FileStore, files_dir: Path, source_id: str, fork_id: str,
                     messages: list[dict[str, Any]], max_file_bytes: int) -> ForkFiles:
    """
    Copies the source chat's files that `messages` reference into the fork's files folder (FileStore.conversation_dir:
    the media folder of its person or of CarlEgid; new ids, rows not yet inserted). ForkCopyError, with
    nothing left behind, when the copies would take too much of the free disk space.
    """
    result = ForkFiles()
    infos = []
    for file_id in referenced_ids(messages):
        info = files.get(file_id)
        if info and info.get("conversation_id") == source_id and Path(info["path"]).is_file():
            infos.append(info)
    if not infos:
        return result
    sizes = {info["id"]: Path(info["path"]).stat().st_size for info in infos}
    to_copy = sum(size for file_id, size in sizes.items() if size <= max_file_bytes)
    if to_copy > _free_bytes(files_dir) * MAX_FREE_SPACE_SHARE:
        raise ForkCopyError(msg("Not enough free disk space to copy the attachments of the chat"))
    result.folder = files.conversation_dir(fork_id)
    try:
        for info in infos:
            source = Path(info["path"])
            target = files._unique_path(result.folder, info["name"] or source.name)
            if sizes[info["id"]] > max_file_bytes:
                try:
                    os.link(source, target)                      # the same data, no extra space
                except OSError:
                    result.shared.append(info["name"])           # stays the source chat's file
                    continue
            else:
                shutil.copy2(source, target)
            new = {"id": new_id(), "conversation_id": fork_id, "name": target.name, "path": str(target),
                   "mime": info.get("mime") or mimetypes.guess_type(target.name)[0] or "application/octet-stream",
                   "origin": info.get("origin") or "upload", "description": info.get("description"),
                   "created_at": utc_now_iso()}
            new["kind"] = info.get("kind") or guess_kind(new["mime"])
            result.rows.append((new["id"], fork_id, new["name"], new["path"], new["mime"], new["kind"], new["origin"],
                                new["description"], new["created_at"]))
            shown = _row_to_info({**new})
            result.mapping[info["id"]] = {**shown, "_old_path": info["path"]}
    except Exception:
        result.discard()
        raise
    return result

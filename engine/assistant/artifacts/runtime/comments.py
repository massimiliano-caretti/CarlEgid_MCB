"""
Comment threads on an artifact (the `comments` capability, table artifact_comments).

A thread is its first comment and the replies under it; it may be anchored to an element of the page (an anchor
{selector, text, label}: where the comment points, given by the page or by the viewer's click) or be about the
whole artifact. Threads are created, replied to and resolved (resolving again reopens). The thread's author or the
artifact's owner may resolve it.

A comment can be addressed to the assistant (`to_assistant`): the artifact's owner then gets a notification
(the notifications store of engine/assistant/scheduler/task_store.py: the bell, and Web Push when it is set up), and
the assistant reads and answers it with the artifact_comments tool, whose replies have the author kind "assistant".
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any

from engine.assistant.artifacts.runtime.access import Opened, RuntimeRefused
from engine.assistant.artifacts.runtime.viewer import Viewer
from engine.core.i18n import msg
from engine.core.ids import is_valid_id, new_id, utc_now_iso
from engine.core.service_views import Scheduling
from engine.storage.database import Database

logger = logging.getLogger(__name__)

MAX_BODY_CHARS = 4000
MAX_COMMENTS = 2000                         # per artifact, replies included
MAX_ANCHOR_CHARS = 300                      # each field of an anchor
ANCHOR_FIELDS = ("selector", "text", "label")
NOTICE_BODY_CHARS = 500
KIND_USER = "user"
KIND_ASSISTANT = "assistant"
ASSISTANT_NAME = "CarlEgid"


@dataclass(frozen=True)
class Author:
    user_id: str | None
    name: str
    kind: str = KIND_USER

    @classmethod
    def of(cls, viewer: Viewer) -> "Author":
        return cls(viewer.user_id, viewer.display_name, KIND_USER)

    @classmethod
    def assistant(cls) -> "Author":
        return cls(None, ASSISTANT_NAME, KIND_ASSISTANT)


def _body(text: Any) -> str:
    body = text.strip() if isinstance(text, str) else ""
    if not body:
        raise RuntimeRefused(400, msg("Write the comment"))
    if len(body) > MAX_BODY_CHARS:
        raise RuntimeRefused(413, msg("A comment is at most {limit} characters", limit=MAX_BODY_CHARS))
    return body


def clean_anchor(anchor: Any) -> dict[str, str] | None:
    """The anchor's known text fields, each cut to MAX_ANCHOR_CHARS (None: about the whole artifact)."""
    if anchor in (None, "", {}):
        return None
    if isinstance(anchor, str):
        anchor = {"selector": anchor}
    if not isinstance(anchor, dict):
        raise RuntimeRefused(400, msg("An anchor is a selector, a quoted text or a label"))
    cleaned = {name: anchor[name].strip()[:MAX_ANCHOR_CHARS] for name in ANCHOR_FIELDS
               if isinstance(anchor.get(name), str) and anchor[name].strip()}
    return cleaned or None


def _comment(row) -> dict[str, Any]:
    return {"id": row["id"], "author_id": row["author_id"], "author_name": row["author_name"],
            "author_kind": row["author_kind"], "body": row["body"], "to_assistant": bool(row["to_assistant"]),
            "created_at": row["created_at"]}


class ArtifactComments:
    def __init__(self, database: Database):
        self._db = database

    def threads(self, artifact_id: str, include_resolved: bool = True) -> list[dict[str, Any]]:
        """The threads, oldest first, each with its comments in order."""
        rows = self._db.query("SELECT * FROM artifact_comments WHERE artifact_id = ? ORDER BY created_at, rowid",
                              (artifact_id,))
        threads: dict[str, dict[str, Any]] = {}
        for row in rows:
            if row["id"] == row["thread_id"]:
                threads[row["id"]] = {"id": row["id"], "anchor": json.loads(row["anchor"]) if row["anchor"] else None,
                                      "resolved": bool(row["resolved"]), "resolved_by": row["resolved_by"],
                                      "author_id": row["author_id"], "to_assistant": bool(row["to_assistant"]),
                                      "created_at": row["created_at"], "updated_at": row["updated_at"],
                                      "comments": []}
            thread = threads.get(row["thread_id"])
            if thread is not None:
                thread["comments"].append(_comment(row))
                thread["to_assistant"] = thread["to_assistant"] or bool(row["to_assistant"])
        return [thread for thread in threads.values() if include_resolved or not thread["resolved"]]

    def thread(self, artifact_id: str, thread_id: str) -> dict[str, Any]:
        """One thread of the artifact, else RuntimeRefused(404)."""
        if is_valid_id(thread_id):
            for thread in self.threads(artifact_id):
                if thread["id"] == thread_id:
                    return thread
        raise RuntimeRefused(404, msg("Comment not found"))

    def create(self, artifact_id: str, author: Author, body: Any, anchor: Any = None,
               to_assistant: bool = False) -> dict[str, Any]:
        text, place = _body(body), clean_anchor(anchor)
        comment_id = new_id()
        self._insert(artifact_id, comment_id, comment_id, author, text, place, to_assistant)
        return self.thread(artifact_id, comment_id)

    def reply(self, artifact_id: str, thread_id: str, author: Author, body: Any,
              to_assistant: bool = False) -> dict[str, Any]:
        text = _body(body)
        self.thread(artifact_id, thread_id)                     # 404 when it is not a thread of this artifact
        self._insert(artifact_id, new_id(), thread_id, author, text, None, to_assistant)
        with self._db.transaction() as connection:
            connection.execute("UPDATE artifact_comments SET updated_at = ? WHERE id = ?", (utc_now_iso(), thread_id))
        return self.thread(artifact_id, thread_id)

    def resolve(self, artifact_id: str, thread_id: str, resolved: bool, by: str) -> dict[str, Any]:
        self.thread(artifact_id, thread_id)
        with self._db.transaction() as connection:
            connection.execute("UPDATE artifact_comments SET resolved = ?, resolved_by = ?, updated_at = ? WHERE id = ?",
                               (1 if resolved else 0, by if resolved else None, utc_now_iso(), thread_id))
        return self.thread(artifact_id, thread_id)

    def _insert(self, artifact_id: str, comment_id: str, thread_id: str, author: Author, body: str,
                anchor: dict[str, str] | None, to_assistant: bool) -> None:
        now = utc_now_iso()
        with self._db.transaction() as connection:
            count = connection.execute("SELECT COUNT(*) FROM artifact_comments WHERE artifact_id = ?",
                                       (artifact_id,)).fetchone()[0]
            if count >= MAX_COMMENTS:
                raise RuntimeRefused(413, msg("This artifact holds at most {limit} comments", limit=MAX_COMMENTS))
            connection.execute(
                "INSERT INTO artifact_comments (id, artifact_id, thread_id, author_id, author_name, author_kind, body, "
                "anchor, to_assistant, resolved, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)",
                (comment_id, artifact_id, thread_id, author.user_id, author.name[:80], author.kind, body,
                 json.dumps(anchor, ensure_ascii=False) if anchor else None, 1 if to_assistant else 0, now, now))


def may_resolve(thread: dict[str, Any], viewer: Viewer) -> bool:
    """The thread's author or the artifact's owner."""
    return viewer.is_owner or (viewer.user_id is not None and thread.get("author_id") == viewer.user_id)


def notify_assistant(services: Scheduling, opened: Opened, body: str) -> bool:
    """A comment addressed to the assistant: a notification to the artifact's owner (False: no notifications store)."""
    scheduler = services.scheduler
    if scheduler is None:
        logger.info("Comment for the assistant on artifact %s: no notifications store", opened.artifact_id)
        return False
    title = str(opened.artifact.get("title") or opened.artifact_id)
    scheduler.tasks.notify(opened.owner_id, msg("A comment for CarlEgid on the artifact {title}", title=title),
                           body[:NOTICE_BODY_CHARS])
    return True

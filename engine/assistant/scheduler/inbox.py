"""
Results inbox: what ran while the person was away, one item per unattended run.

  sources   scheduled     a scheduled task or recipe that ran at its time (engine/assistant/scheduler/scheduler_service.py)
            triggered     a task started by its event (folder, page, mail, feed, forge, chat) or by the inbound trigger
            manual        "Run now" of a saved automation (it runs in the background, nobody follows it)
            background    a turn woken by a finished background task (engine/agents/chat/background_wake.py)
            forge_review  a pull request review drafted by the forge watcher (engine/integrations/forge/watcher.py)
            forge_bot     a reply drafted by the @carlegid bot (engine/integrations/forge/bot.py)
  status    completed | failed | draft (waits for the owner's click) | posting | posted | dismissed

An item keeps its title (a msg() title also its template, translated when shown), a short detail, the chat of the run
and a link; a draft also keeps its payload (what the Post button sends). Recording never breaks a run: a failure is
logged and the run goes on. The badge of the interface counts the unread items.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from engine.core.i18n import localization_fields
from engine.core.ids import new_id, utc_now_iso
from engine.storage.database import Database
from engine.core.service_views import Scheduling


logger = logging.getLogger(__name__)

SOURCES = ("scheduled", "triggered", "manual", "background", "forge_review", "forge_bot")
COMPLETED, FAILED, DRAFT, POSTING, POSTED, DISMISSED = "completed", "failed", "draft", "posting", "posted", "dismissed"
STATUSES = (COMPLETED, FAILED, DRAFT, POSTING, POSTED, DISMISSED)
MAX_DETAIL_CHARS = 2000
MAX_TITLE_CHARS = 200
MAX_LISTED = 100


# --------------------------------------------------------------------------- #
# Rows
# --------------------------------------------------------------------------- #

def _item(row) -> dict[str, Any]:
    item = {key: row[key] for key in row.keys()}
    item["read"] = bool(item["read"])
    for name in ("title_params", "payload"):
        try:
            item[name] = json.loads(item[name]) if item[name] else {}
        except ValueError:                           # a damaged value: the stored text is shown
            item[name] = {}
    return item


class InboxStore:
    """The inbox_items table of the main database (migration step 6)."""

    def __init__(self, database: Database):
        self._db = database

    def add(self, user_id: str | None, title: str, source: str, status: str, conversation_id: str | None = None,
            task_id: str | None = None, detail: str = "", link: str = "", payload: dict | None = None) -> dict[str, Any]:
        if source not in SOURCES or status not in STATUSES:
            raise ValueError(f"unknown inbox source or status: {source} / {status}")
        title_i18n, now, item_id = localization_fields(title), utc_now_iso(), new_id()
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO inbox_items (id, user_id, title, title_key, title_params, source, status, conversation_id, "
                "task_id, detail, link, payload, created_at, updated_at, read) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)",
                (item_id, user_id, str(title)[:MAX_TITLE_CHARS], title_i18n.get("key"),
                 json.dumps(title_i18n["params"], ensure_ascii=False) if title_i18n else None, source, status,
                 conversation_id, task_id, str(detail or "")[:MAX_DETAIL_CHARS], str(link or "")[:500],
                 json.dumps(payload, ensure_ascii=False) if payload else None, now, now))
        return self.get(item_id) or {}

    def get(self, item_id: str) -> dict[str, Any] | None:
        rows = self._db.query("SELECT * FROM inbox_items WHERE id = ?", (item_id,))
        return _item(rows[0]) if rows else None

    def list(self, user_id: str | None, unread_only: bool = False, limit: int = MAX_LISTED) -> list[dict[str, Any]]:
        sql = "SELECT * FROM inbox_items WHERE user_id IS ?" + (" AND read = 0" if unread_only else "")
        rows = self._db.query(sql + " ORDER BY created_at DESC, rowid DESC LIMIT ?", (user_id, max(1, int(limit))))
        return [_item(row) for row in rows]

    def unread(self, user_id: str | None) -> int:
        return int(self._db.query("SELECT COUNT(*) FROM inbox_items WHERE user_id IS ? AND read = 0", (user_id,))[0][0])

    def mark_read(self, user_id: str | None, item_ids: list[str] | None = None) -> None:
        with self._db.transaction() as conn:
            if item_ids:
                conn.executemany("UPDATE inbox_items SET read = 1 WHERE id = ? AND user_id IS ?",
                                 [(item_id, user_id) for item_id in item_ids])
            else:
                conn.execute("UPDATE inbox_items SET read = 1 WHERE user_id IS ?", (user_id,))

    def claim(self, item_id: str, before: str = DRAFT, after: str = POSTING) -> dict[str, Any] | None:
        """Moves an item from `before` to `after` in one statement: two clicks on Post can never both win."""
        with self._db.transaction() as conn:
            changed = conn.execute("UPDATE inbox_items SET status = ?, updated_at = ? WHERE id = ? AND status = ?",
                                   (after, utc_now_iso(), item_id, before)).rowcount
        return self.get(item_id) if changed else None

    def update(self, item_id: str, status: str | None = None, detail: str | None = None, link: str | None = None,
               payload: dict | None = None) -> dict[str, Any] | None:
        """New status / detail / link; payload fields are merged into the stored payload."""
        item = self.get(item_id)
        if item is None:
            return None
        if status is not None and status not in STATUSES:
            raise ValueError(f"unknown inbox status: {status}")
        merged = {**item["payload"], **(payload or {})}
        with self._db.transaction() as conn:
            conn.execute("UPDATE inbox_items SET status = ?, detail = ?, link = ?, payload = ?, updated_at = ? WHERE id = ?",
                         (status or item["status"], (item["detail"] if detail is None else str(detail))[:MAX_DETAIL_CHARS],
                          item["link"] if link is None else str(link)[:500],
                          json.dumps(merged, ensure_ascii=False) if merged else None, utc_now_iso(), item_id))
        return self.get(item_id)


# --------------------------------------------------------------------------- #
# Recording from the runs (never breaks one)
# --------------------------------------------------------------------------- #

def inbox_of(services: Scheduling) -> InboxStore | None:
    scheduler = getattr(services, "scheduler", None)
    return getattr(scheduler, "inbox", None)


def record(services: Scheduling, user_id: str | None, title: str, source: str, status: str,
           conversation_id: str | None = None, **fields: Any) -> dict[str, Any] | None:
    """One inbox item for an unattended run; None (and a log line) when the inbox is missing or the write fails."""
    inbox = inbox_of(services)
    if inbox is None:
        return None
    try:
        return inbox.add(user_id, title, source, status, conversation_id, **fields)
    except Exception as exc:                          # the inbox is a help: never the run's failure
        logger.warning("Inbox item not recorded: %s", exc)
        return None


def task_source(task: dict) -> str:
    """scheduled, or triggered for a task that runs on an event."""
    return "triggered" if task.get("schedule_type") == "event" else "scheduled"

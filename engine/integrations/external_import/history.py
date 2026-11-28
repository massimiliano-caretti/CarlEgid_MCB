"""
The chat history of Claude Code and Cursor as CarlEgid chats: preview, then the owner's choice (package docstring).

build_history() lists every session found (claude_history.py, cursor_history.py) with its project, dates, message
count, whether it is already imported and a digest of the file as read; nothing is written. import_sessions() imports
ONLY the sessions the owner ticked, each one when its digest is still the one of the preview (a session that changed
meanwhile is skipped and named: preview again), and never a session already imported (engine/storage/
conversation_import.py keeps (source, original id)). An imported chat belongs to the owner who imported it, keeps the
session's title and timestamps, and holds text only: nothing in it is ever run.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from engine.core.i18n import msg
from engine.core.service_views import ConversationStorage
from engine.integrations.external_import import claude_history, cursor_history
from engine.storage import conversation_import, space_routing

READERS = {claude_history.SOURCE: claude_history, cursor_history.SOURCE: cursor_history}
MAX_LISTED = 500
MAX_PER_IMPORT = 100


class HistoryRefused(ValueError):
    """Nothing chosen, or too many sessions in one confirmation."""


def session_id(row: dict[str, Any]) -> str:
    return f"{row['source']}:{row['original_id']}"


def _rows(home: Path, problems: list[str]) -> list[dict[str, Any]]:
    rows = []
    for reader in READERS.values():
        try:
            rows += reader.sessions(home, problems)
        except Exception as exc:                        # a format nobody foresaw: that source is left out, not the page
            problems.append(msg("{file} could not be read: {error}", file=reader.SOURCE, error=str(exc)[:200]))
    return sorted(rows, key=lambda row: row["updated"], reverse=True)


def build_history(services: ConversationStorage, home: Path | None = None) -> dict[str, Any]:
    """{sessions, problems, total}: the sessions found, newest first (at most MAX_LISTED), nothing written."""
    home = Path(home or Path.home())
    problems: list[str] = []
    rows = _rows(home, problems)
    imported = {source: conversation_import.imported_ids(services.database, source) for source in READERS}
    sessions = [{"id": session_id(row), "source": row["source"], "project": row["project"], "title": row["title"],
                 "started": row["started"], "updated": row["updated"], "messages": row["messages"],
                 "digest": row["digest"], "conversation_id": imported[row["source"]].get(row["original_id"], "")}
                for row in rows[:MAX_LISTED]]
    if len(rows) > MAX_LISTED:
        problems.append(msg("Only the {count} most recent sessions are listed", count=MAX_LISTED))
    return {"sessions": sessions, "problems": [str(problem) for problem in problems], "total": len(rows)}


def import_sessions(services: ConversationStorage, user_id: str | None, chosen: list[dict[str, str]],
                    home: Path | None = None) -> dict[str, Any]:
    """
    Imports the chosen sessions [{id, digest}] (HistoryRefused when none or too many); returns {"imported":
    [{id, conversation_id, title}], "skipped": [reason]}.
    """
    if not chosen:
        raise HistoryRefused(msg("Choose at least one session"))
    if len(chosen) > MAX_PER_IMPORT:
        raise HistoryRefused(msg("At most {count} sessions at a time", count=MAX_PER_IMPORT))
    home = Path(home or Path.home())
    with space_routing.system_scope(services.database, user_id):   # coding sessions: CarlEgid's chats
        return _import_chosen(services, user_id, chosen, home)


def _import_chosen(services: ConversationStorage, user_id: str | None, chosen: list[dict[str, str]],
                   home: Path) -> dict[str, Any]:
    rows = {session_id(row): row for row in _rows(home, [])}
    imported: list[dict[str, str]] = []
    skipped: list[str] = []
    for choice in chosen:
        row = rows.get(str(choice.get("id")))
        if row is None:
            skipped.append(msg("{session}: not found any more", session=str(choice.get("id"))[:120]))
            continue
        if choice.get("digest") != row["digest"]:
            skipped.append(msg("{session}: changed since the preview, look at the new preview and choose again",
                               session=row["title"]))
            continue
        try:
            session = READERS[row["source"]].conversation(row)
        except OSError as exc:
            skipped.append(msg("{file} could not be read: {error}", file=row["title"], error=exc.strerror or exc))
            continue
        conversation_id = conversation_import.import_conversation(
            services.database, source=row["source"], original_id=row["original_id"], title=session["title"],
            user_id=user_id, messages=session["messages"], created_at=session["started"],
            updated_at=session["updated"])
        if conversation_id is None:
            skipped.append(msg("{session}: already imported", session=row["title"]))
            continue
        imported.append({"id": session_id(row), "conversation_id": conversation_id, "title": session["title"]})
    return {"imported": imported, "skipped": [str(reason) for reason in skipped]}

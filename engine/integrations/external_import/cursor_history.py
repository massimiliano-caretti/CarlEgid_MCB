"""
Cursor's chat history, READ ONLY and best effort: the SQLite files Cursor (a VS Code fork) keeps under its user folder
(~/.config/Cursor/User on Linux, ~/Library/Application Support/Cursor/User on macOS, ~/AppData/Roaming/Cursor/User
on Windows), opened with mode=ro&immutable=1 (no lock taken, nothing written, not even a journal):

  workspaceStorage/<hash>/state.vscdb   ItemTable 'workbench.panel.aichat.view.aichat.chatdata': the older chat
                                        panel, {"tabs": [{tabId, chatTitle, lastSendTime, bubbles: [{type: user|ai,
                                        text|rawText}]}]}; the folder from workspaceStorage/<hash>/workspace.json
  globalStorage/state.vscdb             cursorDiskKV 'composerData:<id>': the composer / agent chats {composerId, name,
                                        createdAt, lastUpdatedAt, conversation: [{type: 1 user | 2 assistant, text}]}
                                        or, in newer versions, fullConversationHeadersOnly [{bubbleId, type}] with
                                        each bubble under 'bubbleId:<composerId>:<bubbleId>'
Cursor changes these formats without notice: a file, key or value in another shape is skipped (a problem named for
an unreadable file), never guessed at. Only the text of the messages is kept, masked like Claude Code's.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from engine.core.i18n import msg
from engine.integrations.external_import.claude_history import MAX_MESSAGES, TITLE_CHARS, cut, iso, masked

SOURCE = "cursor"
CHAT_KEY = "workbench.panel.aichat.view.aichat.chatdata"
MAX_VALUE_BYTES = 32 * 1024 * 1024
MAX_WORKSPACES = 500
MAX_COMPOSERS = 2000
USER_TYPES, ASSISTANT_TYPES = ("user", 1, "1"), ("ai", "assistant", 2, "2")


def user_folders(home: Path) -> list[Path]:
    """Cursor's user folder on this system (the ones that exist)."""
    candidates = [home / ".config" / "Cursor" / "User", home / "Library" / "Application Support" / "Cursor" / "User",
                  home / "AppData" / "Roaming" / "Cursor" / "User"]
    return [folder for folder in candidates if folder.is_dir()]


def _open(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro&immutable=1", uri=True)


def _value(connection: sqlite3.Connection, table: str, key: str) -> Any:
    row = connection.execute(f"SELECT value FROM {table} WHERE key = ? AND length(value) <= ?",   # noqa: S608
                             (key, MAX_VALUE_BYTES)).fetchone()
    return _json(row[0]) if row else None


def _json(raw: Any) -> Any:
    try:
        return json.loads(raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw)
    except (TypeError, ValueError):
        return None


def _text(bubble: Any) -> str:
    if not isinstance(bubble, dict):
        return ""
    for key in ("text", "rawText"):                     # richText is the editor's JSON: never shown
        if isinstance(bubble.get(key), str) and bubble[key].strip():
            return bubble[key].strip()
    return ""


def _messages(bubbles: list[Any], stamp: str) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = []
    for bubble in bubbles:
        kind = bubble.get("type") if isinstance(bubble, dict) else None
        role = "user" if kind in USER_TYPES else "assistant" if kind in ASSISTANT_TYPES else ""
        text = _text(bubble)
        if not role or not text:
            continue
        if messages and messages[-1]["role"] == role:
            messages[-1]["content"] += "\n\n" + text
        elif len(messages) < MAX_MESSAGES:
            messages.append({"role": role, "content": text, "created_at": stamp, "model": None})
    for message in messages:
        message["content"] = masked(cut(message["content"]))
    return messages


def _session(original_id: str, title: Any, project: str, started: Any, updated: Any,
             messages: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not messages:
        return None
    first = next((item["content"] for item in messages if item["role"] == "user"), "")
    name = title if isinstance(title, str) and title.strip() else first or original_id
    started, updated = iso(started) if started else "", iso(updated) if updated else ""
    if messages and started:
        messages[0]["created_at"] = messages[0]["created_at"] or started
    if updated:
        messages[-1]["created_at"] = updated
    digest = hashlib.sha256(json.dumps([name, messages], sort_keys=True).encode("utf-8")).hexdigest()
    return {"original_id": original_id, "source": SOURCE, "project": project, "digest": digest,
            "title": masked(" ".join(name.split())[:TITLE_CHARS]), "started": started or updated,
            "updated": updated or started, "messages": len(messages), "conversation": messages}


# --------------------------------------------------------------------------- #
# The two places
# --------------------------------------------------------------------------- #

def _workspace_folder(folder: Path, home: Path) -> str:
    try:
        data = _json((folder / "workspace.json").read_text(encoding="utf-8"))
    except OSError:
        data = None
    uri = (data.get("folder") or data.get("workspace") or "") if isinstance(data, dict) else ""
    path = unquote(str(uri).removeprefix("file://")) if str(uri).startswith("file://") else ""
    try:
        return "~/" + Path(path).relative_to(home).as_posix() if path else folder.name
    except ValueError:
        return path


def _panel_chats(user: Path, home: Path, problems: list[str]) -> list[dict[str, Any]]:
    rows = []
    folders = sorted((user / "workspaceStorage").glob("*/state.vscdb"))[:MAX_WORKSPACES]
    for database in folders:
        try:
            with closing(_open(database)) as connection:
                data = _value(connection, "ItemTable", CHAT_KEY)
        except sqlite3.Error as exc:
            problems.append(msg("{file} could not be read: {error}", file=f"Cursor {database.parent.name}/state.vscdb",
                                error=str(exc)[:120]))
            continue
        tabs = data.get("tabs") if isinstance(data, dict) else None
        if not isinstance(tabs, list):
            continue
        project = _workspace_folder(database.parent, home)
        for tab in tabs:
            if not isinstance(tab, dict) or not isinstance(tab.get("bubbles"), list) or not tab.get("tabId"):
                continue
            stamp = tab.get("lastSendTime")
            session = _session(f"chat:{tab['tabId']}", tab.get("chatTitle"), project, stamp, stamp,
                               _messages(tab["bubbles"], iso(stamp) if stamp else ""))
            if session:
                rows.append(session)
    return rows


def _composers(user: Path, problems: list[str]) -> list[dict[str, Any]]:
    database = user / "globalStorage" / "state.vscdb"
    if not database.is_file():
        return []
    rows = []
    try:
        with closing(_open(database)) as connection:
            if not connection.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'cursorDiskKV'"
                                      ).fetchone():
                return []
            found = connection.execute("SELECT key, value FROM cursorDiskKV WHERE key LIKE 'composerData:%' AND "
                                       "length(value) <= ? LIMIT ?", (MAX_VALUE_BYTES, MAX_COMPOSERS)).fetchall()
            for key, raw in found:
                data = _json(raw)
                if not isinstance(data, dict):
                    continue
                composer = str(data.get("composerId") or key.split(":", 1)[1])
                bubbles = data.get("conversation")
                if not isinstance(bubbles, list):
                    headers = data.get("fullConversationHeadersOnly")
                    bubbles = [_value(connection, "cursorDiskKV", f"bubbleId:{composer}:{header.get('bubbleId')}")
                               for header in headers[:MAX_MESSAGES] if isinstance(header, dict)] \
                        if isinstance(headers, list) else []
                stamp = iso(data["createdAt"]) if data.get("createdAt") else ""
                session = _session(f"composer:{composer}", data.get("name"), "Cursor", data.get("createdAt"),
                                   data.get("lastUpdatedAt") or data.get("createdAt"), _messages(bubbles, stamp))
                if session:
                    rows.append(session)
    except sqlite3.Error as exc:
        problems.append(msg("{file} could not be read: {error}", file="Cursor globalStorage/state.vscdb",
                            error=str(exc)[:120]))
    return rows


def sessions(home: Path, problems: list[str]) -> list[dict[str, Any]]:
    """The listing rows of every Cursor chat found, newest first (each row carries its messages: `conversation`)."""
    rows: dict[str, dict[str, Any]] = {}
    for user in user_folders(home):
        for row in _panel_chats(user, home, problems) + _composers(user, problems):
            rows.setdefault(row["original_id"], row)
    return sorted(rows.values(), key=lambda row: row["updated"], reverse=True)


def conversation(row: dict[str, Any]) -> dict[str, Any]:
    """The full session of a listing row (already read by the listing)."""
    return {"title": row["title"], "messages": row["conversation"], "started": row["started"],
            "updated": row["updated"]}

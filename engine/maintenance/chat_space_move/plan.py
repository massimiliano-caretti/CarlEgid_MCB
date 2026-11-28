"""
Which chats and long-term memories leave the default chat space, and for which space (the owner, 2026-11-21).

  CarlEgid's chats   the chats named on the command line, and the VS Code client's coding chats (the extension asked
                     its editor feeds about them, /api/editor/<feed>/<chat> in the engine's log, and the chat has a
                     code folder or a coding run): to CarlEgid's space with one user (system_user: the main account,
                     the owner's decision, or the chat's own user). Their memories go with them: only those MADE in
                     one of them (memories.source_conversation_id) for the same user; a memory made elsewhere stays.
  another account    every chat of an account that is not the main person's owner and has a person of its own, with
                     ALL the long-term memories of that account (memories.user_id): to that person's space.

Every other chat stays. Nothing here writes: the plan is read from the framework's file with the default space's file
attached, and lists what it leaves too (other chats that look like coding chats, memories of a deleted coding chat)
for the owner to decide.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from engine.core import persons
from engine.storage import space_ids

EDITOR_FEED = re.compile(r"/api/editor/[a-z_-]+/([0-9A-Za-z_-]{8,64})\b")
SYSTEM_USER_MAIN, SYSTEM_USER_CHAT = "main", "chat"


@dataclass
class Plan:
    default_space: str
    main_user: str | None
    chats: dict[str, str] = field(default_factory=dict)          # conversation id -> target space
    memories: dict[str, str] = field(default_factory=dict)       # memory id -> target space
    reasons: dict[str, str] = field(default_factory=dict)        # conversation id -> why it moves
    left: list[dict] = field(default_factory=list)                # what looks movable and stays (for the owner)

    def targets(self) -> list[str]:
        return sorted(set(self.chats.values()) | set(self.memories.values()))


def editor_chats(log_file: Path | None) -> set[str]:
    """The chats the VS Code extension's editor feeds asked about (the engine's access log)."""
    found: set[str] = set()
    if log_file is None or not Path(log_file).is_file():
        return found
    with open(log_file, encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if "/api/editor/" in line:
                found.update(match.group(1) for match in EDITOR_FEED.finditer(line))
    return found


def _rows(connection: sqlite3.Connection, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
    return connection.execute(sql, params).fetchall()


def _chats(connection: sqlite3.Connection) -> dict[str, sqlite3.Row]:
    return {row["id"]: row for row in _rows(connection, """
        SELECT c.id, c.user_id, c.title, c.code_folder, c.temporary,
               (SELECT count(*) FROM messages m WHERE m.conversation_id = c.id) AS n_messages,
               (SELECT count(*) FROM task_runs r WHERE r.conversation_id = c.id AND r.coding = 1) AS coding_runs
        FROM conversations c""")}


def coding_chat(chat: sqlite3.Row) -> bool:
    return bool(chat["code_folder"]) or chat["coding_runs"] > 0 or str(chat["id"]).startswith("vscode")


def owners(data_dir: Path) -> dict[str, str]:
    """user id -> id of the account's own reference person (person.json: role main, owner)."""
    found = {}
    for person_id, folder in persons.folders(data_dir).items():
        who = persons.identity(folder, person_id)
        if who.role == "main" and who.owner:
            found.setdefault(str(who.owner), person_id)
    return found


def build(connection: sqlite3.Connection, data_dir: Path, default_space: str, carlegid_chats: set[str],
          editor_log: Path | None = None, system_user: str = SYSTEM_USER_MAIN) -> Plan:
    """The plan (module docstring); `connection`: the framework's file with the default space's attached."""
    connection.row_factory = sqlite3.Row
    main_person = space_ids.parse(default_space)[1]
    by_owner = owners(data_dir)
    main_user = next((user for user, person in by_owner.items() if person == main_person), None)
    plan = Plan(default_space, main_user)
    chats = _chats(connection)
    vscode = {chat for chat in editor_chats(editor_log) if chat in chats and coding_chat(chats[chat])}

    for chat_id in sorted(carlegid_chats | vscode):
        chat = chats.get(chat_id)
        if chat is None:
            continue                                       # not in the default space (moved already)
        user = main_user if system_user == SYSTEM_USER_MAIN else chat["user_id"]
        plan.chats[chat_id] = space_ids.system_space(user)
        plan.reasons[chat_id] = "named" if chat_id in carlegid_chats else "vscode coding chat"
    for chat_id, target in list(plan.chats.items()):
        for row in _rows(connection, "SELECT id FROM memories WHERE source_conversation_id = ? AND user_id IS ?",
                         (chat_id, chats[chat_id]["user_id"])):
            plan.memories[row["id"]] = target

    for user, person_id in sorted(by_owner.items()):
        if user == main_user or person_id == main_person:
            continue
        target = space_ids.person_space(person_id)
        for chat_id, chat in chats.items():
            if chat["user_id"] == user and chat_id not in plan.chats:
                plan.chats[chat_id] = target
                plan.reasons[chat_id] = "another account's chat"
        for row in _rows(connection, "SELECT id FROM memories WHERE user_id = ?", (user,)):
            plan.memories[row["id"]] = target

    _left(connection, plan, chats, by_owner)
    return plan


def _left(connection: sqlite3.Connection, plan: Plan, chats: dict[str, sqlite3.Row], by_owner: dict[str, str]) -> None:
    """What stays though it may belong elsewhere: coding-looking chats, chats of accounts without a person, and the
    memories made in a chat that no longer exists (their origin cannot be proven)."""
    for chat_id, chat in sorted(chats.items()):
        if chat_id in plan.chats:
            continue
        user = chat["user_id"]
        kind = ("main account" if user == plan.main_user else "guest" if user is None
                else "account with a person" if user in by_owner else "account without a person")
        if coding_chat(chat) or kind == "account without a person":
            plan.left.append({"chat": chat_id, "user": kind, "code_folder": bool(chat["code_folder"]),
                              "coding_runs": chat["coding_runs"], "messages": chat["n_messages"],
                              "title_chars": len(chat["title"] or "")})
    orphans = _rows(connection, "SELECT user_id, type, count(*) AS n FROM memories WHERE source_conversation_id IS "
                                "NOT NULL AND source_conversation_id NOT IN (SELECT id FROM conversations) "
                                "GROUP BY user_id, type ORDER BY user_id, type")
    for row in orphans:
        if row["user_id"] is not None and row["user_id"] not in (plan.main_user,) and row["user_id"] in by_owner:
            continue                                       # another account's: they move with the account
        plan.left.append({"memories_of_deleted_chats": row["n"], "type": row["type"],
                          "user": "main account" if row["user_id"] == plan.main_user else
                          "guest" if row["user_id"] is None else "other"})


__all__ = ["Plan", "SYSTEM_USER_CHAT", "SYSTEM_USER_MAIN", "build", "coding_chat", "editor_chats", "owners"]

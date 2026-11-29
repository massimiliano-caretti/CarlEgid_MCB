"""
FEAT-18: shared channels with threads and @ mentions of CarlEgid (Open WebUI Channels): the accounts of this
CarlEgid write to each other in named channels, answer a message in its thread, and mention @CarlEgid to have the
Entity answer there. Not the messaging channels (Telegram, Matrix...: engine/integrations/channels).

  create / update / remove     the owner's: a channel's name, its members (account ids; the owner sees every one)
  visible(services, access)    the channels this account may read (a member, or the owner)
  post(...)                    a message, or a reply in a thread (parent_id: the thread's first message); @username
                               of a member sends them a notice (and a push to their devices); a mention
                               of @CarlEgid queues the Entity's answer in that thread (one at a time per channel, at
                               most MAX_PENDING waiting: a flood of mentions gets no more answers meanwhile)
  messages(...)                a channel's first messages with their reply counts, or one thread; `after` (an id)
                               returns only what came later (the page polls it)
  answer(...)                  the Entity's answer: the thread (or the channel's last messages) as the context, the
                               model of the person who mentioned it (their groups' limit applies), no tools

Main migration step 31: team_channels, team_channel_members, team_channel_messages.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

from engine.core.ids import new_id, utc_now_iso
from typing import Protocol

from engine.core.service_views import ChatModels, ConversationStorage, Scheduling

logger = logging.getLogger(__name__)

NAME = re.compile(r"^[\w][\w .'\-]{0,59}$", re.UNICODE)
MENTION = re.compile(r"(?i)(?<![\w@])@carlegid\b")
PEOPLE = re.compile(r"(?<![\w@])@([A-Za-z0-9_.\-]{3,32})")
MAX_TEXT = 8000
MAX_CHANNELS = 200
MAX_MEMBERS = 500
PAGE = 200
CONTEXT_MESSAGES = 30
MAX_PENDING = 3                         # answers queued per channel: more mentions meanwhile get none (no flood)
ENTITY = "CarlEgid"
SYSTEM = ("You are CarlEgid, answering in the team channel #{name} of this CarlEgid installation. Several people "
          "write here; each message starts with its author's name. Answer the last message that mentions you, "
          "briefly and in its language. You have no tools here: when the request needs files, the web or actions, "
          "say so and suggest a private chat.")

_tasks: set[asyncio.Task] = set()
_locks: dict[str, asyncio.Lock] = {}
_pending: dict[str, int] = {}


class ChannelProblem(ValueError):
    """Why the request cannot be done (shown to the person)."""


class ChannelServices(ChatModels, Scheduling, Protocol):
    """What a message needs: the stores, the models (CarlEgid's answer) and the notices (a mention)."""


# ------------------------------------------------------------------------------------------------- channels

def _row(services: ConversationStorage, channel_id: str) -> dict | None:
    rows = services.database.query("SELECT id, name, created_by, created_at, archived FROM team_channels WHERE id = ?",
                                   (channel_id,))
    return dict(rows[0]) if rows else None


def _members(services: ConversationStorage, channel_id: str) -> list[str]:
    return [row["user_id"] for row in services.database.query(
        "SELECT user_id FROM team_channel_members WHERE channel_id = ? ORDER BY user_id", (channel_id,))]


def _existing_accounts(services: ConversationStorage, ids: list) -> list[str]:
    users = getattr(services, "users", None)
    found = []
    for user_id in dict.fromkeys(str(item) for item in ids or []):
        if users is not None and users.get(user_id) is not None:
            found.append(user_id)
    return found[:MAX_MEMBERS]


def create(services: ConversationStorage, name: str, members: list | None, created_by: str | None) -> dict:
    name = str(name or "").strip().lstrip("#")
    if not NAME.match(name):
        raise ChannelProblem("a channel name: letters, digits, spaces, . ' - _ (at most 60)")
    db = services.database
    if len(db.query("SELECT id FROM team_channels")) >= MAX_CHANNELS:
        raise ChannelProblem(f"at most {MAX_CHANNELS} channels")
    if db.query("SELECT id FROM team_channels WHERE name = ? COLLATE NOCASE", (name,)):
        raise ChannelProblem("a channel with this name exists")
    channel_id = new_id()
    with db.transaction() as conn:
        conn.execute("INSERT INTO team_channels (id, name, created_by, created_at, archived) VALUES (?, ?, ?, ?, 0)",
                     (channel_id, name, created_by, utc_now_iso()))
        conn.executemany("INSERT INTO team_channel_members (channel_id, user_id) VALUES (?, ?)",
                         [(channel_id, user_id) for user_id in _existing_accounts(services, members or [])])
    return describe(services, channel_id)


def update(services: ConversationStorage, channel_id: str, name: str | None = None, members: list | None = None,
           archived: bool | None = None) -> dict:
    if _row(services, channel_id) is None:
        raise ChannelProblem("no such channel")
    db = services.database
    with db.transaction() as conn:
        if name is not None:
            name = str(name).strip().lstrip("#")
            if not NAME.match(name):
                raise ChannelProblem("a channel name: letters, digits, spaces, . ' - _ (at most 60)")
            clash = conn.execute("SELECT id FROM team_channels WHERE name = ? COLLATE NOCASE AND id != ?",
                                 (name, channel_id)).fetchall()
            if clash:
                raise ChannelProblem("a channel with this name exists")
            conn.execute("UPDATE team_channels SET name = ? WHERE id = ?", (name, channel_id))
        if archived is not None:
            conn.execute("UPDATE team_channels SET archived = ? WHERE id = ?", (int(bool(archived)), channel_id))
        if members is not None:
            conn.execute("DELETE FROM team_channel_members WHERE channel_id = ?", (channel_id,))
            conn.executemany("INSERT INTO team_channel_members (channel_id, user_id) VALUES (?, ?)",
                             [(channel_id, user_id) for user_id in _existing_accounts(services, members)])
    return describe(services, channel_id)


def remove(services: ConversationStorage, channel_id: str) -> bool:
    with services.database.transaction() as conn:
        conn.execute("DELETE FROM team_channel_messages WHERE channel_id = ?", (channel_id,))
        conn.execute("DELETE FROM team_channel_members WHERE channel_id = ?", (channel_id,))
        gone = conn.execute("DELETE FROM team_channels WHERE id = ?", (channel_id,)).rowcount
    return bool(gone)


def forget_user(conn: Any, user_id: str) -> None:
    """A deleted account leaves every channel (its messages stay, without a name)."""
    conn.execute("DELETE FROM team_channel_members WHERE user_id = ?", (user_id,))


def describe(services: ConversationStorage, channel_id: str) -> dict:
    row = _row(services, channel_id) or {}
    last = services.database.query("SELECT MAX(created_at) AS at, COUNT(*) AS n FROM team_channel_messages "
                                   "WHERE channel_id = ?", (channel_id,))
    return {**row, "archived": bool(row.get("archived")), "members": _members(services, channel_id),
            "messages": int(last[0]["n"] or 0) if last else 0, "last_at": last[0]["at"] if last else None}


def _readable(services: ConversationStorage, channel_id: str, user_id: str | None, owner: bool) -> dict:
    row = _row(services, channel_id)
    if row is None:
        raise ChannelProblem("no such channel")
    if not owner and (user_id is None or user_id not in _members(services, channel_id)):
        raise PermissionError("you are not a member of this channel")
    return row


def visible(services: ConversationStorage, user_id: str | None, owner: bool) -> list[dict]:
    if owner:
        ids = [row["id"] for row in services.database.query("SELECT id FROM team_channels ORDER BY name COLLATE NOCASE")]
    else:
        ids = [row["channel_id"] for row in services.database.query(
            "SELECT m.channel_id FROM team_channel_members m JOIN team_channels c ON c.id = m.channel_id "
            "WHERE m.user_id = ? ORDER BY c.name COLLATE NOCASE", (user_id,))] if user_id else []
    return [describe(services, channel_id) for channel_id in ids]


# ------------------------------------------------------------------------------------------------- messages

def _author_name(services: ConversationStorage, user_id: str | None, assistant: bool) -> str:
    if assistant:
        return ENTITY
    if not user_id:
        return "owner"                                        # this computer, nobody signed in: the owner
    user = services.users.get(user_id) if getattr(services, "users", None) is not None else None
    return str((user or {}).get("display_name") or (user or {}).get("username") or "a former member")


def _message(services: ConversationStorage, row: Any) -> dict:
    item = dict(row)
    item["assistant"] = bool(item.get("assistant"))
    item["author"] = _author_name(services, item.get("user_id"), item["assistant"])
    return item


def post(services: ChannelServices, channel_id: str, user_id: str | None, owner: bool, text: str,
         parent_id: str | None = None) -> dict:
    row = _readable(services, channel_id, user_id, owner)
    if row["archived"]:
        raise ChannelProblem("this channel is archived")
    text = str(text or "").strip()
    if not text or len(text) > MAX_TEXT:
        raise ChannelProblem(f"a message of 1 to {MAX_TEXT} characters")
    db = services.database
    if parent_id:
        parent = db.query("SELECT id, parent_id FROM team_channel_messages WHERE id = ? AND channel_id = ?",
                          (parent_id, channel_id))
        if not parent:
            raise ChannelProblem("no such thread in this channel")
        parent_id = parent[0]["parent_id"] or parent[0]["id"]          # a reply to a reply: the same thread
    message_id = new_id()
    with db.transaction() as conn:
        conn.execute("INSERT INTO team_channel_messages (id, channel_id, parent_id, user_id, assistant, text, model, "
                     "created_at) VALUES (?, ?, ?, ?, 0, ?, NULL, ?)",
                     (message_id, channel_id, parent_id, user_id, text, utc_now_iso()))
    message = _message(services, db.query("SELECT * FROM team_channel_messages WHERE id = ?", (message_id,))[0])
    named = {name.lower() for name in PEOPLE.findall(text)} - {ENTITY.lower()}
    if named:
        _notify_people(services, row, message, named)
    if MENTION.search(text) and _pending.get(channel_id, 0) < MAX_PENDING:
        message["answering"] = True
        _pending[channel_id] = _pending.get(channel_id, 0) + 1
        task = asyncio.get_running_loop().create_task(answer(services, row, message, user_id))
        _tasks.add(task)
        task.add_done_callback(_tasks.discard)
        task.add_done_callback(lambda _task: _pending.__setitem__(channel_id, max(0, _pending.get(channel_id, 1) - 1)))
    return message


def _tasks_of(services: ChannelServices):
    return getattr(getattr(services, "scheduler", None), "tasks", None)


def _notify_people(services: ChannelServices, channel: dict, message: dict, names: set[str]) -> None:
    """A notice (and a push to their devices) for every member named @username, never the author."""
    tasks = _tasks_of(services)
    if tasks is None:
        return
    members = set(_members(services, channel["id"]))
    for user in services.users.list_users():
        if user["username"].lower() in names and user["id"] != message.get("user_id") and \
                (user["id"] in members or user.get("role") == "admin"):
            tasks.notify(user["id"], f"{message['author']} mentioned you in #{channel['name']}", message["text"][:300])


def messages(services: ConversationStorage, channel_id: str, user_id: str | None, owner: bool, thread: str | None = None,
             after: str | None = None) -> list[dict]:
    _readable(services, channel_id, user_id, owner)
    db = services.database
    since = 0                                                  # the insertion order (the times are to the second)
    if after:
        found = db.query("SELECT rowid AS n FROM team_channel_messages WHERE id = ?", (after,))
        since = int(found[0]["n"]) if found else 0
    if thread:
        rows = db.query("SELECT * FROM team_channel_messages WHERE channel_id = ? AND (id = ? OR parent_id = ?) "
                        "AND rowid > ? ORDER BY rowid LIMIT ?", (channel_id, thread, thread, since, PAGE))
        return [_message(services, row) for row in rows]
    rows = db.query(
        "SELECT m.*, (SELECT COUNT(*) FROM team_channel_messages r WHERE r.parent_id = m.id) AS replies "
        "FROM team_channel_messages m WHERE m.channel_id = ? AND m.parent_id IS NULL AND m.rowid > ? "
        "ORDER BY m.rowid DESC LIMIT ?", (channel_id, since, PAGE))
    return [_message(services, row) for row in reversed(rows)]


def _context(services: ConversationStorage, channel: dict, message: dict) -> list[dict]:
    db = services.database
    root = message.get("parent_id") or message["id"]
    rows = db.query("SELECT * FROM team_channel_messages WHERE channel_id = ? AND (id = ? OR parent_id = ?) "
                    "ORDER BY rowid", (channel["id"], root, root))
    if len(rows) < 2:                                          # a fresh mention: the channel's recent messages
        rows = list(reversed(db.query("SELECT * FROM team_channel_messages WHERE channel_id = ? AND parent_id IS NULL "
                                      "ORDER BY rowid DESC LIMIT ?", (channel["id"], CONTEXT_MESSAGES))))
    turns = [{"role": "system", "content": SYSTEM.format(name=channel["name"])}]
    for row in rows[-CONTEXT_MESSAGES:]:
        if row["assistant"]:
            turns.append({"role": "assistant", "content": row["text"]})
        else:
            turns.append({"role": "user", "content": f"{_author_name(services, row['user_id'], False)}: {row['text']}"})
    return turns


def model_for(services: ConversationStorage, user_id: str | None) -> str:
    from engine.security.auth.user_groups import model_gate

    settings = services.settings
    wanted = str(getattr(getattr(settings, "router", None), "fast_model", "") or settings.ollama.default_model)
    return model_gate(services, user_id, wanted)


async def answer(services: ChannelServices, channel: dict, message: dict, user_id: str | None) -> dict | None:
    """The Entity's answer in the mention's thread (an error is written there too, so nobody waits for nothing)."""
    lock = _locks.setdefault(channel["id"], asyncio.Lock())
    async with lock:
        model = model_for(services, user_id)
        try:
            reply = await services.ollama.chat(model, _context(services, channel, message))
            text = str(reply.get("content") or "").strip() or "(no answer)"
        except Exception as exc:                               # noqa: BLE001 - told in the thread
            logger.warning("Team channel answer failed: %s", exc)
            text = f"I could not answer now ({type(exc).__name__})."
        root = message.get("parent_id") or message["id"]
        message_id = new_id()
        with services.database.transaction() as conn:
            conn.execute("INSERT INTO team_channel_messages (id, channel_id, parent_id, user_id, assistant, text, "
                         "model, created_at) VALUES (?, ?, ?, NULL, 1, ?, ?, ?)",
                         (message_id, channel["id"], root, text[:MAX_TEXT], model, utc_now_iso()))
        tasks = _tasks_of(services)
        if tasks is not None and user_id:                       # the person who asked: the answer is there
            tasks.notify(user_id, f"CarlEgid answered in #{channel['name']}", text[:300])
        return _message(services, services.database.query("SELECT * FROM team_channel_messages WHERE id = ?",
                                                          (message_id,))[0])


async def settled() -> None:
    """Every queued answer finished (tests; the engine's shutdown)."""
    while _tasks:
        await asyncio.gather(*list(_tasks), return_exceptions=True)


__all__ = ["ChannelProblem", "answer", "create", "describe", "messages", "post", "remove", "settled", "update",
           "visible"]

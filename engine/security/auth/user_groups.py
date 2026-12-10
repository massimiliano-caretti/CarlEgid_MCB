"""
FEAT-19: groups of accounts and what each group may use, set by the owner (Settings > Users and network > Groups).

    groups        user_groups (id, name), user_group_members (group, user), user_group_grants (group, kind, value);
                  main migration step 29
    kinds         model        a chat model by name ("qwen3.5:9b", a remote endpoint's model)
                  tool_group   a group of tools ("web", "documents", "code", ... the tools' `group`); the GENERAL
                               tools and the turn's own controls (find_tools, ask_user, think, load_instructions)
                               are never taken away
                  collection   a documents collection another account shared (its id): the account's OWN documents
                               and collections are never limited, only what others share with it; checked where the
                               collections are listed and searched, with the owner's own share check
                               (engine/knowledge/index_collections.py collection_gate: discovery and run time)
The rule, the same for every kind, safe for what exists: an account in no group, or whose groups grant nothing of a
kind, keeps today's access to that kind (no list = no limit); an account whose groups grant some values of a kind
may use only the union of them. The owner (an admin account, or this computer with nobody signed in) is never
limited. allowed(...) is answered from memory: the rows are read once per change (a version counter), so the check
before every tool call costs a dictionary lookup.

    allowed(services, user_id, kind)      None = no limit, else the frozenset of allowed values
    tool_refusal(tool, services, user_id) why this account's groups refuse the tool (None = allowed)
    model_gate(services, user_id, model)  the model itself when allowed, else the first allowed one (sorted)
    change_membership(services, user_id, add, remove)   one account in / out of some groups (the SSO sign-in's sync)
    collection_allowed(services, user_id, collection)   a collection row this account may use (its own: always)
"""

from __future__ import annotations

import re
import threading
from typing import Any

from engine.core.ids import new_id, utc_now_iso
from engine.core.service_views import ConversationStorage

KINDS = ("model", "tool_group", "collection")
ALWAYS_TOOL_GROUPS = frozenset({"general"})
ALWAYS_TOOLS = frozenset({"find_tools", "ask_user", "think", "load_instructions"})   # the turn's own controls
NAME = re.compile(r"^[\w .'-]{1,60}$", re.UNICODE)
VALUE = re.compile(r"^[\w.:/@+-]{1,200}$")
MAX_GROUPS = 200

_lock = threading.Lock()
_version = [0]
_cache: dict[Any, tuple[int, dict[str, frozenset | None]]] = {}


class GroupProblem(ValueError):
    """A group change that cannot be made (shown to the owner)."""


def _changed() -> None:
    with _lock:
        _version[0] += 1
        _cache.clear()


def _owner(services: ConversationStorage, user_id: str) -> bool:
    users = getattr(services, "users", None)
    user = users.get(user_id) if users is not None else None
    return bool(user) and user.get("role") == "admin"


def allowed(services: ConversationStorage, user_id: str | None, kind: str) -> frozenset | None:
    if user_id is None:
        return None                                      # this computer, nobody signed in: the owner
    with _lock:
        cached = _cache.get(user_id)
        if cached is not None and cached[0] == _version[0]:
            return cached[1].get(kind)
        version = _version[0]
    if _owner(services, user_id):
        limits: dict[str, frozenset | None] = {name: None for name in KINDS}
    else:
        rows = services.database.query(
            """SELECT g.kind, g.value FROM user_group_grants g JOIN user_group_members m ON m.group_id = g.group_id
               WHERE m.user_id = ?""", (user_id,))
        found: dict[str, set] = {}
        for row in rows:
            found.setdefault(row["kind"], set()).add(row["value"])
        limits = {name: frozenset(found[name]) if name in found else None for name in KINDS}
    with _lock:
        if _version[0] == version:
            _cache[user_id] = (version, limits)
    return limits.get(kind)


def version() -> int:
    """The groups' change counter: a cache built on the memberships (quotas.py) is read again when it moves."""
    with _lock:
        return _version[0]


def account_changed() -> None:
    """A role or an account changed (the cache keeps who is the owner): read again at the next check."""
    _changed()


def tool_refusal(tool: Any, services: ConversationStorage, user_id: str | None) -> str | None:
    group = str(getattr(tool, "group", "") or "")
    if group in ALWAYS_TOOL_GROUPS or getattr(tool, "name", "") in ALWAYS_TOOLS:
        return None
    permitted = allowed(services, user_id, "tool_group")
    if permitted is None or group in permitted:
        return None
    return f"the tool {tool.name} ({group}) is not allowed for this account's groups"


def model_gate(services: ConversationStorage, user_id: str | None, model: str) -> str:
    permitted = allowed(services, user_id, "model")
    if permitted is None or model in permitted:
        return model
    return sorted(permitted)[0]


def collection_allowed(services: ConversationStorage, user_id: str | None, collection: dict) -> bool:
    """A collection shared by another account is usable only when this account's groups list it, or list none."""
    if collection.get("user_id") == user_id:
        return True                                      # its own documents are never limited
    permitted = allowed(services, user_id, "collection")
    return permitted is None or str(collection.get("id") or "") in permitted


def collection_gate(services: ConversationStorage):
    """The check the knowledge index applies to every shared collection it lists or opens (wired by services)."""
    def gate(user_id: str | None, collection: dict) -> bool:
        return collection_allowed(services, user_id, collection)
    return gate


# ------------------------------------------------------------------------------------------------- the owner's edits

def listing(services: ConversationStorage) -> list[dict[str, Any]]:
    db = services.database
    groups = [dict(row) for row in db.query("SELECT id, name, created_at FROM user_groups ORDER BY name COLLATE NOCASE")]
    members: dict[str, list[str]] = {}
    for row in db.query("SELECT group_id, user_id FROM user_group_members"):
        members.setdefault(row["group_id"], []).append(row["user_id"])
    grants: dict[str, dict[str, list[str]]] = {}
    for row in db.query("SELECT group_id, kind, value FROM user_group_grants ORDER BY value"):
        grants.setdefault(row["group_id"], {}).setdefault(row["kind"], []).append(row["value"])
    return [{**group, "members": sorted(members.get(group["id"], [])),
             "grants": {kind: grants.get(group["id"], {}).get(kind, []) for kind in KINDS}} for group in groups]


def create(services: ConversationStorage, name: str) -> dict[str, Any]:
    name = str(name or "").strip()
    if not NAME.match(name):
        raise GroupProblem("a group name: letters, digits, spaces, . ' - _ (at most 60)")
    db = services.database
    if len(db.query("SELECT id FROM user_groups")) >= MAX_GROUPS:
        raise GroupProblem(f"at most {MAX_GROUPS} groups")
    if db.query("SELECT id FROM user_groups WHERE name = ? COLLATE NOCASE", (name,)):
        raise GroupProblem("a group with this name exists")
    group_id = new_id()
    with db.transaction() as conn:
        conn.execute("INSERT INTO user_groups (id, name, created_at) VALUES (?, ?, ?)", (group_id, name, utc_now_iso()))
    _changed()
    return next(group for group in listing(services) if group["id"] == group_id)


def update(services: ConversationStorage, group_id: str, members: list[str] | None = None,
           grants: dict[str, list[str]] | None = None, name: str | None = None) -> dict[str, Any]:
    """Replaces the members and / or the grants of a group (each list given replaces the old one)."""
    db = services.database
    if not db.query("SELECT id FROM user_groups WHERE id = ?", (group_id,)):
        raise LookupError(group_id)
    if members is not None:
        unknown = [user for user in members if services.users.get(user) is None]
        if unknown:
            raise GroupProblem(f"unknown accounts: {', '.join(unknown[:5])}")
    clean: dict[str, list[str]] = {}
    for kind, values in (grants or {}).items():
        if kind not in KINDS:
            raise GroupProblem(f"kind must be one of {', '.join(KINDS)}")
        bad = [value for value in values if not VALUE.match(str(value))]
        if bad:
            raise GroupProblem(f"not a {kind} name: {bad[0][:60]}")
        clean[kind] = sorted(set(map(str, values)))
    with db.transaction() as conn:
        if name is not None:
            if not NAME.match(name.strip()):
                raise GroupProblem("a group name: letters, digits, spaces, . ' - _ (at most 60)")
            conn.execute("UPDATE user_groups SET name = ? WHERE id = ?", (name.strip(), group_id))
        if members is not None:
            conn.execute("DELETE FROM user_group_members WHERE group_id = ?", (group_id,))
            conn.executemany("INSERT INTO user_group_members (group_id, user_id) VALUES (?, ?)",
                             [(group_id, user) for user in sorted(set(members))])
        for kind, values in clean.items():
            conn.execute("DELETE FROM user_group_grants WHERE group_id = ? AND kind = ?", (group_id, kind))
            conn.executemany("INSERT INTO user_group_grants (group_id, kind, value) VALUES (?, ?, ?)",
                             [(group_id, kind, value) for value in values])
    _changed()
    return next(group for group in listing(services) if group["id"] == group_id)


def delete(services: ConversationStorage, group_id: str) -> bool:
    with services.database.transaction() as conn:
        conn.execute("DELETE FROM user_group_grants WHERE group_id = ?", (group_id,))
        conn.execute("DELETE FROM user_group_members WHERE group_id = ?", (group_id,))
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'knowledge_collection_groups'"
                        ).fetchone():                    # PC-4.3: the collections shared with it
            conn.execute("DELETE FROM knowledge_collection_groups WHERE group_id = ?", (group_id,))
        from engine.security.auth.quotas import forget
        forget(conn, "group", group_id)                  # PC-4.4: its daily quota
        gone = conn.execute("DELETE FROM user_groups WHERE id = ?", (group_id,)).rowcount
    _changed()
    return bool(gone)


def change_membership(services: ConversationStorage, user_id: str, add: list[str] | tuple = (),
                      remove: list[str] | tuple = ()) -> None:
    """One account into and out of some groups (ids), every other member kept (the sign-in's group sync,
    sso_groups.py; update() replaces a group's whole list): applied at the next check."""
    add, remove = sorted(set(add)), sorted(set(remove) - set(add))
    if not add and not remove:
        return
    with services.database.transaction() as conn:
        conn.executemany("INSERT OR IGNORE INTO user_group_members (group_id, user_id) SELECT id, ? FROM user_groups "
                         "WHERE id = ?", [(user_id, group_id) for group_id in add])
        conn.executemany("DELETE FROM user_group_members WHERE group_id = ? AND user_id = ?",
                         [(group_id, user_id) for group_id in remove])
    _changed()


def forget_user(services: ConversationStorage, user_id: str) -> None:
    """An account deleted: out of every group (account_cleanup)."""
    with services.database.transaction() as conn:
        conn.execute("DELETE FROM user_group_members WHERE user_id = ?", (user_id,))
        from engine.security.auth.quotas import forget
        forget(conn, "user", user_id)                    # PC-4.4: its daily quota
    _changed()


__all__ = ["ALWAYS_TOOLS", "ALWAYS_TOOL_GROUPS", "GroupProblem", "KINDS", "account_changed", "allowed",
           "change_membership", "collection_allowed", "collection_gate", "create", "delete", "forget_user", "listing",
           "model_gate", "tool_refusal", "update", "version"]

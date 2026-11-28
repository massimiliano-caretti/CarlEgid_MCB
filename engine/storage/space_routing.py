"""
Where a request or a job runs among the chat spaces (engine/storage/chat_spaces.py; storage.chat_spaces, off).

Every helper is a no-op on a plain Database (the switch off: one file, everything as before), so callers need no
check of their own:

  routed(db)              the database is the router with more than one file
  enter(db, space)        the rest of this request / task runs in `space` (None or the default one = the default)
  enter_chat(db, id)      ... in the space a chat is registered in (no row = the default space)
  locate(db, table, col, value)   the space holding a row (a message, a file, a shared link...): the default first
  gather(db, fn)          fn() once in every space, the results in a list (cross-chat code)
  system_turn()           this context runs in one of CarlEgid's own spaces (the system: no person, no self)

The context variable is set without a reset where a request or a job starts: each request and each task has its own
context (asyncio and the thread pools copy it), so nothing leaks to another one.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Callable, Iterator, TypeVar

from engine.storage import chat_sides, space_ids
from engine.storage.chat_spaces import CHAT_SPACE, ChatSpaces, chat_space

T = TypeVar("T")


def routed(database: Any) -> bool:
    return isinstance(database, ChatSpaces) and database.enabled


def default_space(database: Any) -> str:
    return database.default_space if routed(database) else ""


def is_system(space: str | None) -> bool:
    return str(space or "").startswith(f"{space_ids.SYSTEM}:")


def system_turn() -> bool:
    """This request, turn or job runs in CarlEgid's own chat space (set only when the router is on)."""
    return is_system(CHAT_SPACE.get())


def enter(database: Any, space: str | None) -> None:
    if routed(database):
        CHAT_SPACE.set(None if not space or space == database.default_space else space)


@contextmanager
def system_scope(database: Any, user_id: str | None, active: bool = True) -> Iterator[None]:
    """A block in CarlEgid's own chat space with this user (a chat it makes is CarlEgid's: a code review's temporary
    chat, a recipe, an import of coding sessions); nothing without the router or when not `active`."""
    if not active or not routed(database):
        yield
        return
    with chat_space(space_ids.system_space(user_id)):
        yield


def space_of_chat(database: Any, conversation_id: str | None) -> str | None:
    """The registered space of a chat; None = the default space (or no router)."""
    if not routed(database) or not conversation_id:
        return None
    return space_ids.space_of(database.default, conversation_id)


def enter_chat(database: Any, conversation_id: str | None) -> str | None:
    """The rest of the request runs in the chat's space; returns it (None = the default)."""
    if not routed(database) or not conversation_id:
        return None
    space = space_of_chat(database, conversation_id)
    enter(database, space)
    return space


def register_here(database: Any, conn, conversation_id: str) -> None:
    """In the transaction that creates a chat: its row in the registry when the current space is not the default one
    (every way of creating a chat goes through it: the turn, the scheduler, /v1, an import, a fork), and its side in
    every space (CHS-1: CarlEgid.SYSTEM or the space's person, never changed afterwards)."""
    if not routed(database):
        return
    if database.space != database.default_space:
        conn.execute("INSERT OR REPLACE INTO chat_spaces (conversation_id, space) VALUES (?, ?)",
                     (conversation_id, database.space))
    chat_sides.record(conn, conversation_id, chat_sides.side_of_space(database.space))


def unregister(database: Any, conn, conversation_id: str) -> None:
    """In the transaction that deletes a chat: its registry row and its side go with it."""
    if routed(database):
        conn.execute("DELETE FROM chat_spaces WHERE conversation_id = ?", (conversation_id,))
        chat_sides.forget(conn, conversation_id)


def in_default(database: Any, conversation_id: str) -> bool:
    """The chat is a row of the default space's file (a chat of before, no registry row)."""
    target = database.default if routed(database) else database
    return bool(target.query("SELECT 1 FROM conversations WHERE id = ?", (conversation_id,)))


def known(database: Any, conversation_id: str) -> bool:
    """The id names a chat of any space (a deterministic id is never made twice)."""
    return bool(space_of_chat(database, conversation_id)) or in_default(database, conversation_id)


def locate(database: Any, table: str, column: str, value: Any) -> str | None:
    """The space whose file holds the row (`table` a person table, `column` indexed); None = the default space or
    nowhere (the caller's 404 stays the default space's)."""
    if not routed(database):
        return None
    sql = f"SELECT 1 FROM {table} WHERE {column} = ? LIMIT 1"
    for space in database.spaces():
        with chat_space(space):
            if database.query(sql, (value,)):
                return None if space == database.default_space else space
    return None


def gather(database: Any, fn: Callable[[], T]) -> list[T]:
    """fn() in every space (the default first), each result in order; one call without the router."""
    if not routed(database):
        return [fn()]
    found = []
    for space in database.spaces():
        with chat_space(space):
            found.append(fn())
    return found


def each(database: Any, fn: Callable[[str], T]) -> list[tuple[str, T]]:
    """(space, fn(space)) in every space; ("", fn("")) without the router."""
    if not routed(database):
        return [("", fn(""))]
    found = []
    for space in database.spaces():
        with chat_space(space):
            found.append((space, fn(space)))
    return found


__all__ = ["default_space", "each", "enter", "enter_chat", "gather", "in_default", "is_system", "known", "locate",
           "register_here", "routed", "space_of_chat", "system_scope", "system_turn", "unregister"]

"""
What is left of the chat spaces (storage.chat_spaces, retired: one chats' database, no router): the few names code
still being trimmed imports. Each answers as the single database always did; the module goes once nothing imports it.

  system_turn()        False: no turn runs in a chat space of CarlEgid's own
  routed(db)           False: there is no router
  gather(db, fn)       [fn()]
  each(db, fn)         [("", fn(""))]
"""

from __future__ import annotations

from typing import Any, Callable, TypeVar

T = TypeVar("T")


def system_turn() -> bool:
    return False


def routed(database: Any) -> bool:
    return False


def gather(database: Any, fn: Callable[[], T]) -> list[T]:
    return [fn()]


def each(database: Any, fn: Callable[[str], T]) -> list[tuple[str, T]]:
    return [("", fn(""))]


__all__ = ["each", "gather", "routed", "system_turn"]

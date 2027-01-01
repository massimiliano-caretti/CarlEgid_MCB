"""
A temporary chat's turn: `with turn(layout):` (the chat runner) runs the work inside for that chat. The ContextVar
itself and its readers are engine/core/temporary_scope.py (re-exported here). Entering a scope installs the write
guard and the temporary-folder hook once (write_guard.py): nothing changes in a process that never runs one.
"""

from __future__ import annotations

import contextlib
from typing import Iterator

from engine.core.temporary_scope import active, current, enter, keeps_nothing, leave, subprocess_env
from engine.storage.temporary_chat.layout import Layout

__all__ = ["active", "current", "keeps_nothing", "subprocess_env", "turn"]


@contextlib.contextmanager
def turn(layout: Layout | None) -> Iterator[Layout | None]:
    """The work inside runs for this temporary chat (None: an ordinary chat, nothing changes)."""
    if layout is None:
        yield None
        return
    from engine.storage.temporary_chat import write_guard
    write_guard.install()
    layout.root.mkdir(parents=True, exist_ok=True)      # before the guard: its folder is the one place it may write
    token = enter(layout)
    try:
        yield layout
    finally:
        leave(token)

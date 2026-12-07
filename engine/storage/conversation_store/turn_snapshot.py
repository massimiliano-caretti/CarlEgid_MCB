"""
The turn's read-only message snapshot (I217 M1 d): one read of the chat per turn instead of one per reader.

A chat turn read the whole chat ~20 times (list_messages: the cache spares the SQL, but every call copies every
message: 18 and 24 reads counted in two scripted turns, 2026-12-01). The turn now opens ONE TurnMessages
(engine/agents/chat/runner.py _run_phases, bound to the turn's context), and the read-only readers ask
`chat_messages(services, id)`. It lives in the storage layer so that every reader may import it (agents, memory,
domains):

  - inside the turn, for the turn's own chat: the store's read-only view (views.py), read once, then only the messages
    the turn appends are added (no copy of the chat again); any other change to the chat (an edit, a deletion, an
    attachment) makes the next call read it again, so a reader never sees an outdated chat;
  - anywhere else (another chat, a background job, a store without views, a test fake): list_messages, as before.

What a reader receives is a new list of FrozenMessage (a dict that refuses every change, its lists and dicts frozen
too): a reader that wants to change a message copies it first ({**message, ...}); a reader that changed what it got
stays on list_messages. The context is inherited by the tasks and the threads (asyncio.to_thread) the turn starts.
"""

from __future__ import annotations

import threading
from contextvars import ContextVar, Token
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from engine.core.service_views import ConversationStorage
    from engine.storage.conversation_store import ConversationStore

_CURRENT: ContextVar["TurnMessages | None"] = ContextVar("carlegid_turn_messages", default=None)


class TurnMessages:
    """The turn's view of its chat: `messages()` is a list of frozen messages, read once and kept current."""

    def __init__(self, store: Any, conversation_id: str):
        self.store = store
        self.conversation_id = conversation_id
        self._view = None
        self._lock = threading.Lock()
        self.full_reads = 0              # whole-chat reads (the first, and after a change that was not an append)
        self.calls = 0

    def messages(self) -> list:
        with self._lock:
            view = self.store.message_view(self.conversation_id, self._view)
            self.calls += 1
            if view is not self._view and view.full:
                self.full_reads += 1
            self._view = view
            return list(view.messages)


def begin(store: Any, conversation_id: str) -> tuple[TurnMessages | None, Token | None]:
    """The turn's snapshot bound to the current context ((None, None) for a store without read-only views)."""
    if not conversation_id or not callable(getattr(store, "message_view", None)):
        return None, None
    snapshot = TurnMessages(store, conversation_id)
    return snapshot, _CURRENT.set(snapshot)


def end(token: Token | None) -> None:
    if token is None:
        return
    try:
        _CURRENT.reset(token)
    except ValueError:                   # ended from another context (a cleanup run elsewhere): just unbind here
        _CURRENT.set(None)


def current() -> TurnMessages | None:
    return _CURRENT.get()


def chat_messages(services: ConversationStorage | ConversationStore, conversation_id: str) -> list:
    """
    The visible messages of a chat for a READ-ONLY reader: the turn's snapshot for the turn's own chat (frozen
    messages), else list_messages (fresh copies). Raises what list_messages raises.
    """
    store = getattr(services, "conversations", services)
    snapshot = _CURRENT.get()
    if snapshot is not None and snapshot.conversation_id == conversation_id and snapshot.store is store:
        return snapshot.messages()
    return store.list_messages(conversation_id)


__all__ = ["TurnMessages", "begin", "chat_messages", "current", "end"]

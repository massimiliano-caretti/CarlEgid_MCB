"""
Read-only views of a chat's visible messages (I217 M1 d): what a turn reads many times without copying the chat
every time.

    message_view(conversation_id, previous=None)
        a MessageView: the visible messages as a tuple of frozen messages (FrozenMessage: a dict that refuses every
        change, its lists and dicts frozen too, so a reader can never alter what the next reader sees) and the cache
        entry it was read from. Given the previous view of the same chat, nothing is read again while the chat did
        not change, and only the messages appended since are frozen when it changed only by appends (a new message
        goes at the end of the cached list: store._cache_appended). Any other write (an edit, a deletion, statistics,
        an attachment) drops the cached entry, so the next view reads the chat again (`full` True).

The cache of the visible messages (rows._MessageCache) keeps them frozen, so a view freezes nothing: it is a tuple of
the cached messages themselves. list_messages stays as it is: fresh mutable copies for the callers that change what
they receive.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from engine.storage.conversation_store import rows as _rows_module      # MESSAGE_CACHE_CONVERSATIONS read at call time
from engine.storage.conversation_store.rows import _message_to_dict


def _refuse(self, *args, **kwargs):
    raise TypeError(f"a {type(self).__name__} of the turn's message view is read-only: copy it first (dict(...), list(...))")


class FrozenList(list):
    """A list that refuses every change (a plain list for json, isinstance and `+`)."""

    __slots__ = ()
    __setitem__ = __delitem__ = __iadd__ = __imul__ = _refuse
    append = extend = insert = pop = remove = clear = sort = reverse = _refuse

    def __copy__(self) -> list:
        return list(self)

    def __deepcopy__(self, memo: dict) -> list:
        return [thaw(value) for value in self]

    def __reduce__(self):
        return (list, (list(self),))


class FrozenMessage(dict):
    """A dict that refuses every change; `{**message, ...}` and dict(message) give an ordinary dict to change."""

    __slots__ = ()
    __setitem__ = __delitem__ = __ior__ = _refuse
    clear = pop = popitem = setdefault = update = _refuse

    def __copy__(self) -> dict:
        return dict(self)

    def __deepcopy__(self, memo: dict) -> dict:
        return {key: thaw(value) for key, value in self.items()}

    def __reduce__(self):
        return (dict, (dict(self),))


def freeze(value: Any) -> Any:
    """A frozen copy of a JSON-like value (dicts and lists, at every depth)."""
    if isinstance(value, dict):
        return FrozenMessage({key: freeze(item) for key, item in value.items()})
    if isinstance(value, list):
        return FrozenList(freeze(item) for item in value)
    return value


def thaw(value: Any) -> Any:
    """An ordinary, changeable copy of a frozen value."""
    if isinstance(value, dict):
        return {key: thaw(item) for key, item in value.items()}
    if isinstance(value, list):
        return [thaw(item) for item in value]
    return value


def freeze_message(message: dict[str, Any]) -> FrozenMessage:
    """One stored message frozen: only its lists and dicts are copied (the strings are shared). A frozen one as it is."""
    if type(message) is FrozenMessage:
        return message
    frozen = dict(message)
    for key in ("tool_calls", "attachments", "stats"):
        value = frozen.get(key)
        if isinstance(value, (dict, list)):
            frozen[key] = freeze(value)
    return FrozenMessage(frozen)


@dataclass(frozen=True)
class MessageView:
    """The visible messages of a chat at one moment (oldest first)."""
    conversation_id: str
    messages: tuple[FrozenMessage, ...]
    source: list | None = None          # the cache entry read (its identity tells whether the chat changed since)
    full: bool = True                   # the whole chat was frozen (False: the same, or only the appended tail)


class MessageViewsMixin:
    """message_view of ConversationStore (it uses the store's message cache: self._cache, self._db)."""

    def message_view(self, conversation_id: str, previous: MessageView | None = None) -> MessageView:
        cache, generation = self._cache, getattr(self._db, "generation", 0)
        if previous is not None and previous.conversation_id != conversation_id:
            previous = None
        with cache.lock:
            cache.check_generation(generation)
            entry = cache.entries.get(conversation_id)
            if entry is not None:
                cache.entries.move_to_end(conversation_id)
                known = len(previous.messages) if previous is not None and entry is previous.source else -1
                if known == len(entry):
                    return previous
                appended = list(entry[known:]) if 0 <= known < len(entry) else None
                whole = list(entry) if appended is None else None
            writes_before = cache.writes
        if entry is not None:            # the cached messages are frozen already (store.list_messages, _cache_appended)
            if appended is not None:
                return MessageView(conversation_id, previous.messages + tuple(freeze_message(m) for m in appended),
                                   entry, full=False)
            return MessageView(conversation_id, tuple(freeze_message(m) for m in whole), entry)
        rows = self._db.query("SELECT * FROM messages WHERE conversation_id = ? AND hidden = 0 ORDER BY seq",
                              (conversation_id,))
        messages = [freeze_message(_message_to_dict(row)) for row in rows]
        frozen = tuple(messages)
        with cache.lock:
            cache.check_generation(generation)
            # Cached only when no write happened meanwhile (as list_messages): the rows read could already be stale
            if cache.writes == writes_before and getattr(self._db, "generation", 0) == generation \
                    and conversation_id not in cache.entries:
                cache.entries[conversation_id] = messages
                while len(cache.entries) > _rows_module.MESSAGE_CACHE_CONVERSATIONS:
                    cache.entries.popitem(last=False)
                return MessageView(conversation_id, frozen, messages)
        return MessageView(conversation_id, frozen, None)


__all__ = ["FrozenList", "FrozenMessage", "MessageView", "MessageViewsMixin", "freeze", "freeze_message", "thaw"]

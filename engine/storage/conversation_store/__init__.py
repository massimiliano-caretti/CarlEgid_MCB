"""
Store of conversations and messages (chat history).

The whole context of a chat lives here, whatever model is used: this is why
the model can be changed in the middle of a conversation without losing
anything, because at every turn the context is rebuilt from this store.
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: rows, store. Every name of the old module stays importable from here: its imports,
# then its definitions (re-exports).
import json
import logging
import threading
import weakref
from collections import OrderedDict
from typing import Any

from engine.core.ids import new_id, utc_now_iso
from engine.storage.database import Database

from engine.storage.conversation_store.rows import (
    CLEARED_BY_EMPTY,
    DEFAULT_TITLE,
    LEGACY_DEFAULT_TITLES,
    UPDATABLE,
    _CACHES,
    _CACHES_LOCK,
    _MessageCache,
    _cache_for,
    _conversation_to_dict,
    _copy_message,
    _folder_list,
    _json_copy,
    _json_object,
    _message_to_dict,
    invalidate_message_cache,
    is_default_title,
    like_literal,
    logger,
)
from engine.storage.conversation_store.store import (
    ConversationStore,
)


# Names that tests patch: they live in ONE module (the one that defines them) and are always read from it, so a
# patch of that module is seen by every reader, here included (`from <this package> import name` reads it at call
# time through __getattr__).
_PATCHED = {
    "MESSAGE_CACHE_CONVERSATIONS": "rows",
}


def __getattr__(name):
    if name in _PATCHED:
        import importlib
        return getattr(importlib.import_module(f"{__name__}.{_PATCHED[name]}"), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()) | set(_PATCHED))

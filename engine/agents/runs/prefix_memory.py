"""
What the "unknown" prefix break of a turn's first request is (turn_trace.prefix_break, INF-3 of
docs/research/2026-11-25-inference-speed-study.md).

"unknown" said only that the engine had no request of the chat, agent label and model in memory: 142 of the 9B's 314
breaks in November, the largest group with "history". Ollama outlives CarlEgid, so after a restart its cached prompt
may still be the chat's: whether the new request continues it is worth knowing. The cause is now named:

  new_chat   the request holds no earlier answer: the chat's first turn, nothing to continue;
  evicted    the chat's last request was dropped from the in-memory list (more than PREFIX_CHATS chats since);
  model      the chat's last request went to another model (its own cache, or none);
  label      the chat's last request was another agent's (another label, same model);
  restart    the engine restarted since the chat's last request: the reasons are then those of an ordinary break
             against the request saved at the end of that turn ("none" when the new request extends it, else
             "tools", "num_ctx", "system", "history"), after "restart";
  unknown    nothing known (the chat's last turn was before this file existed, or it could not be read).

The last request of every traced turn (tools hash, num_ctx, one digest per message) is saved with the chat's prompt
state (data/prompt_state/<chat>/<label|model>.prefix.json, deleted with the chat): at most once per turn, never a turn's
failure. Nothing changes what a model is sent.
"""

from __future__ import annotations

import logging
from collections import OrderedDict
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

MAX_EVICTED = 256
_evicted: OrderedDict[tuple, None] = OrderedDict()       # keys dropped from turn_trace's in-memory list in this run


def note_evicted(key: tuple) -> None:
    _evicted[key] = None
    _evicted.move_to_end(key)
    while len(_evicted) > MAX_EVICTED:
        _evicted.popitem(last=False)


def _store(root: Path | None):
    if root is None:
        return None
    from engine.agents.prompts.prompt_state import PromptStateStore
    return PromptStateStore(Path(root).parent)              # traces live in <data>/traces


def _name(key: tuple) -> str:
    return f"{key[1]}|{key[2]}"                             # (chat, label, model)


def save(root: Path | None, key: tuple, entry: tuple[str, Any, tuple[str, ...]]) -> None:
    """The chat's last request for this label and model (tools hash, num_ctx, message digests)."""
    store = _store(root)
    if store is None or not key[0]:
        return
    tools, num_ctx, digests = entry
    store.save_prefix(key[0], _name(key), {"tools": tools, "num_ctx": num_ctx, "digests": list(digests)})


def load(root: Path | None, key: tuple) -> tuple[str, Any, tuple[str, ...]] | None:
    store = _store(root)
    saved = store.load_prefix(key[0], _name(key)) if store is not None and key[0] else None
    if not isinstance(saved, dict) or not isinstance(saved.get("digests"), list):
        return None
    return str(saved.get("tools") or ""), saved.get("num_ctx"), tuple(str(d) for d in saved["digests"])


def unknown_cause(key: tuple, sent: list[dict], known: dict) -> str:
    """The cause of a break with no request of `key` in memory, when it is not a restart. known: the in-memory list."""
    if not any(message.get("role") == "assistant" for message in sent):
        return "new_chat"
    if key in _evicted:
        return "evicted"
    chat, label, model = key
    others = [other for other in known if other[0] == chat]
    if any(other[1] == label for other in others):
        return "model"
    if others:
        return "label"
    return "unknown"


def forget() -> None:
    """Tests: nothing evicted."""
    _evicted.clear()


__all__ = ["forget", "load", "note_evicted", "save", "unknown_cause"]

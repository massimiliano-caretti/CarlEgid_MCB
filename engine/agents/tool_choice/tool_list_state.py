"""
A chat's tool list survives an engine restart (agent.tool_list_survives_restart, on; INF-3 of
docs/research/2026-11-25-inference-speed-study.md).

The prefix breaks named after a restart (engine/agents/runs/prefix_memory.py, "restart") put the tool list first: of
the November turns right after a restart that had a traced turn just before them, 16 changed the tool definitions
before anything else, against 11 the system prompt. The tool definitions open the prompt, so the backend read the whole
chat again although Ollama, which outlives CarlEgid, still held it. Both pieces of the list lived in memory only:
  - the selector's sticky list and the tools enabled with find_tools (tool_selector/selector.py): the first turn after
    a restart offered a fresh selection, mostly 4-16 tools fewer than the turn before;
  - the order of the chat's last request (tool_stability.py).
They are saved with the chat's prompt state (data/prompt_state/<chat>/tools.json, deleted with the chat) whenever one
changes, and read back the first time the chat is seen in this run: the first turn after a restart offers what it
would have offered without the restart. A tool no longer registered is dropped by the registry as before.

The store is set on the selector (ToolSelector.state_store) by the chat runner while the setting is on; without it
(off, tests, a minimal profile) everything stays in memory, as before.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

PARTS = ("sticky", "enabled", "order")


def enabled(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "agent", None), "tool_list_survives_restart", True))


def load(store: Any, conversation_id: str | None) -> dict[str, list[str]]:
    """{part: names} saved for the chat ({} when nothing is saved, or without a store)."""
    if store is None or not conversation_id:
        return {}
    try:
        saved = store.load_tools(conversation_id) or {}
    except Exception as exc:                          # a saving only: the chat starts as a new one
        logger.debug("Tool list of %s not read: %s", conversation_id, exc)
        return {}
    return {part: [str(name) for name in saved[part]] for part in PARTS if isinstance(saved.get(part), list)}


def save(store: Any, conversation_id: str | None, **parts: list[str]) -> None:
    """Saves the given parts of the chat's list, keeping the others as saved."""
    if store is None or not conversation_id:
        return
    try:
        current = load(store, conversation_id)
        current.update({part: list(names) for part, names in parts.items() if part in PARTS})
        store.save_tools(conversation_id, current)
    except Exception as exc:                          # never a turn's failure
        logger.debug("Tool list of %s not saved: %s", conversation_id, exc)


def of(selector: Any) -> Any:
    """The store of the chat's tool lists (the selector's), None when not set."""
    return getattr(selector, "state_store", None)


__all__ = ["enabled", "load", "of", "save"]

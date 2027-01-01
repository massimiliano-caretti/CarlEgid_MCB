"""
A stable tool list within a chat, for the prompt cache (agent.stable_tool_set, off by default).

The tool definitions sit at the start of the prompt (inside the system block of the chat templates): any difference
from the previous request makes the backend read the whole chat again. The selector keeps a sticky list per chat
(engine/agents/tool_choice/tool_selector/) and a turn fitted to a small context keeps its reduced list (engine/agents/tool_choice/tool_fit.py),
but what reached the model still moved between turns of the same chat:
  1. the order: the tools a turn adds (keyword matches, the project's or the media player's tools, a language pack,
     a sticky list started again) are inserted where the step that adds them puts them, so every definition after
     that point differs from the cached prompt even when the next turn offers the same set again;
  2. find_tools in a fitted turn: the enabled tools join the selector's sticky list, so the next turn offers a list
     with a different key, tool_fit recomputes the reduced list from the new request and may leave out the very tools
     enabled the turn before: the model enables them again (one more rebuild and one more cold prompt every turn).

With the setting on:
  - order (stable_order): the turn's tools keep the order of the chat's last request; tools new in this turn follow,
    in their own order. Only the order changes, never the set (every filter of the turn already ran: permissions,
    plan mode, toolbox, custom agents, read-only requests) and the objects are the same: a turn offering the same set
    as the previous one sends byte-identical definitions;
  - find_tools (remember, from the agent loop): the list of the turn after enabling becomes the chat's last list here
    and, in a fitted turn, the reduced list that tool_fit reuses next turn while it still fits and holds what that
    turn needs (tool_fit.remember_turn_tools).
Off: nothing is reordered or remembered and the requests are byte-identical to before.
Kept in memory for the most recent chats only (like the selector's sticky lists), and saved for the first turn after
a restart when a store is given (agent.tool_list_survives_restart, tool_list_state.py).
"""

from __future__ import annotations

from collections import OrderedDict
from typing import Any

MAX_TRACKED_CHATS = 256
_last: OrderedDict[str, tuple[str, ...]] = OrderedDict()     # chat -> tool names of its last request, in order


def enabled(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "agent", None), "stable_tool_set", False))


def stable_order(settings: Any, conversation_id: str | None, tools: list, store: Any = None) -> list:
    """The turn's tools in the order of the chat's last request, new ones after (the same list when off / unknown).
    store: where the order survives a restart (tool_list_state.py; None = memory only)."""
    if not enabled(settings) or not conversation_id or not tools:
        return tools
    previous = _last.get(conversation_id)
    if previous is None and store is not None:
        from engine.agents.tool_choice import tool_list_state
        previous = tuple(tool_list_state.load(store, conversation_id).get("order") or ()) or None
        if previous:
            _last[conversation_id] = previous
    return ordered_like(previous, tools)


def ordered_like(previous: tuple[str, ...] | None, tools: list) -> list:
    """The tools in the order of `previous` (names), the ones it lacks after them in their own order (the same list
    when previous is empty). Only the order changes, never the set or the objects."""
    if not previous:
        return tools
    position = {name: index for index, name in enumerate(previous)}
    unknown = len(position)
    return [tool for _, tool in sorted(enumerate(tools), key=lambda item: (position.get(item[1].name, unknown), item[0]))]


def remember(settings: Any, conversation_id: str | None, names: list[str], store: Any = None) -> None:
    """The tool names (in order) of the chat's latest request: the order the next turn keeps (saved in `store` too
    when it changed)."""
    if not enabled(settings) or not conversation_id:
        return
    if store is not None and _last.get(conversation_id) != tuple(names):
        from engine.agents.tool_choice import tool_list_state
        tool_list_state.save(store, conversation_id, order=list(names))
    _last[conversation_id] = tuple(names)
    _last.move_to_end(conversation_id)
    while len(_last) > MAX_TRACKED_CHATS:
        _last.popitem(last=False)


def last(conversation_id: str) -> tuple[str, ...] | None:
    return _last.get(conversation_id)


def forget() -> None:
    """Tests: no remembered lists."""
    _last.clear()


def sticky_extra(default: int) -> int:
    """How many tools a chat's sticky list may add to its base set before it starts again
    (performance.sticky_extra_tools; TODO.md item 5 measures it). `default`: tool_selector.MAX_STICKY_EXTRA."""
    try:
        from engine.core.settings.loading import get_settings
        return int(getattr(get_settings().performance, "sticky_extra_tools", default))
    except Exception:
        return default

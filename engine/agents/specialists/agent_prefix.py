"""
An agent's prompt opens the same way on every run of it in a chat (RT-7, agent.stable_agent_prefix, OFF by default;
INF-3's stable prefix extended from the main chat to the agents; off = this module is never imported).

A delegated run (specialist_runner.py: a built-in specialist, a custom agent, a domain agent) is a fresh context, and
its prompt opens with its instructions and then its tool definitions (the chat templates render the tools inside the
system block). A backend that still holds an earlier run of the same agent (llama-server's slot or RAM prompt cache, a
second Ollama slot) reuses it only up to the first byte that differs. Two things moved between runs of the same agent:
  - its tools' order: the run's list is put together from the spec, the agent's own filter, its connectors and the
    picture viewer when the brief carries pictures, so one tool more or less moved every definition after it;
  - the coder's repo map, ranked for each task and written at the END of its instructions (coder_context.py).
With the switch on, the tools keep the order of the agent's previous run in the same chat (tool_stability.ordered_like:
the new ones after, the set never changes) and the coder's ranked repo map goes into the run's note (after the
tools, where the time already is) instead of its instructions. Kept in memory for the newest MAX_TRACKED runs.
"""

from __future__ import annotations

from collections import OrderedDict
from typing import Any

MAX_TRACKED = 256
_last: OrderedDict[tuple[str, str, str], tuple[str, ...]] = OrderedDict()   # (chat, agent, model) -> tool order


def enabled(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "agent", None), "stable_agent_prefix", False))


def stable_tools(conversation_id: str | None, agent: str, model: str, tools: list) -> list:
    """The run's tools in the order of this agent's previous run in the chat (remembered for its next run)."""
    from engine.agents.tool_choice.tool_stability import ordered_like

    if not conversation_id or not tools:
        return tools
    key = (conversation_id, agent, model)
    ordered = ordered_like(_last.get(key), tools)
    _last[key] = tuple(getattr(tool, "name", "") for tool in ordered)
    _last.move_to_end(key)
    while len(_last) > MAX_TRACKED:
        _last.popitem(last=False)
    return ordered


def with_ranked_map(note: str, ranked: str) -> str:
    """The run's note with the coder's task-ranked repo map after it ("" = the note unchanged)."""
    return f"{note}\n\n{ranked}" if ranked else note


def forget() -> None:
    """Tests: nothing remembered."""
    _last.clear()

"""
The agent loop's door to the tool dialects (engine/tools/dialects, docs/TOOL_DIALECTS.md, settings.agent.tool_dialect).

A request may choose the dialect of its own turn (ChatTurnRequest.tool_dialect / tool_dialect_standard_only, set on
the loop by loop_run): it is read over settings.agent here, for that turn only. With tool_dialect carlegid (the
default), or in a turn that is not a coding turn, every function here gives back
exactly what the loop had before (the same schema list, messages, texts): nothing changes. In a dialect:

  schemas / definitions   the tool list the model sees (prompting._tool_schemas, the text-tools note of model_call)
  known_calls             the names and schemas a call written in the text may use (model_call's text recovery)
  inbound                 the model's calls by standard names turned into CarlEgid calls, right after the model answered
                          and BEFORE anything reads them: the history, the permission path, the hooks, the audit and
                          the tools all see CarlEgid's canonical calls (one execution path, every safety layer)
  outbound                the history in the harness's form, as the last step before a request is sent
  prompt_parts / rewrite  the harness framing on top of the system prompt; CarlEgid's tool names in its prompt, turn
                          note and step notes replaced by the standard ones
  thinking_off            the dialect's "thinking off" (pi-adapted), unless agent.tool_dialect_thinking is false
"""

from __future__ import annotations

import logging

from engine.tools.dialects import CarlEgid, view_for

logger = logging.getLogger(__name__)


class _TurnAgent:
    """settings.agent with the turn's own dialect choice over it (the request's tool_dialect fields); the rest as is."""

    def __init__(self, agent, overrides: dict):
        self._agent, self._overrides = agent, overrides

    def __getattr__(self, name):
        if name in self._overrides:
            return self._overrides[name]
        return getattr(self._agent, name)


def turn_agent(loop, agent):
    """agent, or agent with the turn's tool_dialect / tool_dialect_standard_only when the request set them."""
    overrides = {name: getattr(loop, name) for name in ("tool_dialect", "tool_dialect_standard_only")
                 if getattr(loop, name, None) is not None}
    return _TurnAgent(agent, overrides) if overrides else agent


def view(loop):
    """The turn's DialectView (None: CarlEgid's own tools), rebuilt only when the turn's tool set changes. A lean-mode
    turn (agent.coding_lean_mode, AgentConfig.lean_mode) has the lean interface alone, whatever agent.tool_dialect."""
    config = loop._config
    lean = bool(getattr(config, "lean_mode", False))
    agent = turn_agent(loop, getattr(getattr(loop._services, "settings", None), "agent", None))
    if not getattr(config, "coding", False) or (
            not lean and str(getattr(agent, "tool_dialect", CarlEgid) or CarlEgid) == CarlEgid):
        return None
    names = (*loop._tools, *getattr(loop, "_hidden_tools", {}))
    key = (names, "lean" if lean else str(agent.tool_dialect), lean or bool(getattr(agent, "tool_dialect_standard_only",
                                                                                     False)))
    cached = loop.__dict__.get("_dialect_view")
    if cached is not None and cached[0] == key:
        return cached[1]
    if lean:
        from engine.tools.dialects.lean import LEAN
        from engine.tools.dialects.view import DialectView
        current = DialectView(LEAN, frozenset(names), standard_only=True)
    else:
        current = view_for(agent, getattr(config.model, "name", ""), names)
    loop.__dict__["_dialect_view"] = (key, current)
    return current


def schemas(loop) -> list[dict]:
    current = view(loop)
    tools = loop._tools.values()
    return [tool.schema() for tool in tools] if current is None else current.schemas(tools)


def definitions(loop) -> list:
    current = view(loop)
    tools = loop._tools.values()
    return [tool.definition() for tool in tools] if current is None else current.definitions(tools)


def known_calls(loop) -> tuple[set, dict]:
    current = view(loop)
    if current is None:
        return set(loop._tools), {name: tool.definition().input_schema for name, tool in loop._tools.items()}
    return current.known_names(loop._tools), current.known_schemas(loop._tools)


def inbound(loop, calls: list[dict]) -> None:
    current = view(loop) if calls else None
    if current is None:
        return
    for call in calls:
        named = call.get("name")
        if current.inbound(call):
            logger.debug("Dialect %s: %s -> %s", current.dialect.name, named, call["name"])


def outbound(loop, messages: list[dict]) -> list[dict]:
    current = view(loop)
    return messages if current is None else current.outbound(messages)


def rewrite(loop, text: str) -> str:
    current = view(loop)
    return text if current is None or not isinstance(text, str) else current.rewrite(text)


def prompt_parts(loop, parts):
    """The system prompt and the turn note in the dialect: its framing first, CarlEgid's tool names rewritten."""
    current = view(loop)
    if current is None:
        return parts
    from engine.agents.prompts.prompts import PromptParts

    cwd = getattr(loop._ctx, "project_root", None) or ""
    framing = f"{current.framing(str(cwd))}\n\n" if current.dialect.framed else ""
    stable = f"{framing}{current.rewrite(parts.stable)}"
    return PromptParts(stable, current.rewrite(parts.dynamic))


def thinking_off(loop) -> bool:
    current = view(loop)
    if current is None or current.dialect.thinking is not False:
        return False
    return bool(getattr(loop._services.settings.agent, "tool_dialect_thinking", True))

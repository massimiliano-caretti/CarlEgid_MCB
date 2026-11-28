"""
Small-context models: the tool set of a turn shrunk to fit the model's largest context instead of refusing the turn.

The overflow guard (engine/llm/context/call_context.py, OllamaClient._fit_options) refuses a request whose prompt cannot fit
the model's largest context with room for the smallest answer (ContextOverflowError). On a model whose maximum is
small (8k), the stable prompt + the tool definitions alone can be that large (~9k tokens), so every turn would be
refused. Here, once per turn, before the first request (agent.fit_tools_to_context, on by default):

  fixed     the stable prompt + the turn note + the user's message, estimated as the guard estimates them
            (call_context.prompt_tokens: the learned per-model factor applied)
  needed    fixed + the tool definitions + MIN_REPLY_TOKENS (the guard's smallest answer)

  - unknown maximum, guard off, or needed <= maximum: the tools are returned unchanged (the same objects, same order:
    the request is byte-identical to the one sent without this module);
  - otherwise the least relevant OPTIONAL tools are dropped, one at a time, until the request fits. Never dropped:
    the minimal set of the mode (MINIMAL_CHAT / find_tools + the lean coding set of engine/agents/strategy/harness_profile.py)
    and the tools the request names (keyword matches of engine/agents/tool_choice/tool_selector/). Relevance = the similarity
    of the tool's description to the request (the selector's cached embeddings); without embeddings, the position in
    the list (the selector puts the base set first and the semantic extras last). The kept tools stay in their order;
  - when even the minimal set cannot fit, nothing is dropped: the guard refuses the request with its message.

The reduced list is STICKY per chat (prompt-cache contract): the next turn of the same chat with the same model,
maximum and offered tools reuses it as long as it still fits and holds what the turn needs; a recomputation prefers
the tools kept before (agent.stable_tool_set: the same model and maximum are enough, and the list after find_tools
is the one reused, engine/agents/tool_choice/tool_stability.py). Inside a turn the list never changes (the agent loop keeps it), except through find_tools: in
a fitted turn the definitions never grow past their fitted size (ToolContext.tool_budget), so the room left for the
turn's messages stays the same: an enabled tool takes the place of optional tools not used in this turn, and one that
cannot is refused; the find_tools result names both. A visible status says how many tools were left out; the
decision ("tool_fit") lists them on the Run page.
"""

from __future__ import annotations

import json
import logging
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any

from engine.core.service_views import SettingsView, ToolCatalogue, ToolTurn
from engine.llm.context import call_context

logger = logging.getLogger(__name__)

# Never dropped in a chat turn (when offered): searching / enabling tools, reading, writing, the web, computing
MINIMAL_CHAT = ("find_tools", "read_file", "list_directory", "write_file", "web_search", "fetch_webpage", "run_python",
                "ask_user")
MAX_TRACKED_CHATS = 256
# Attribute of a tool instance the turn depends on (e.g. the delegate_task that lists the agents offered in the turn
# note, engine/domains/framework/on_demand.py): never dropped (set with keep_when_fitted)
KEEP_ATTRIBUTE = "keep_when_fitted"
_sticky: OrderedDict[str, tuple[tuple, tuple[str, ...]]] = OrderedDict()


@dataclass
class Fit:
    tools: list
    dropped: list[str] = field(default_factory=list)
    maximum: int | None = None
    needed: int = 0              # tokens of the request with every offered tool (+ the smallest answer)
    fitted: int = 0              # tokens with the kept tools
    budget: ToolBudget | None = None  # fitted turns only: what find_tools may do for the rest of the turn
    impossible: bool = False     # even the minimal set does not fit: unchanged, the guard refuses


@dataclass
class ToolBudget:
    """The tool definitions of a fitted turn (ToolContext.tool_budget): their fitted size and what is never removed."""
    tokens: int
    keep: set[str]
    enabled: set[str] = field(default_factory=set)     # enabled with find_tools in this turn: never removed again


def enabled(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "agent", None), "fit_tools_to_context", True))


def minimal_names(coding: bool, essential: set[str]) -> set[str]:
    """The tools a fitted turn always keeps: the minimal set of the mode and the tools the request names."""
    from engine.agents.strategy.harness_profile import LEAN_TOOLS

    base = {"find_tools", *LEAN_TOOLS} if coding else set(MINIMAL_CHAT)
    return base | set(essential)


def keep_when_fitted(tool: Any) -> Any:
    """Marks a tool instance of this turn as never dropped by the fit (returns it)."""
    setattr(tool, KEEP_ATTRIBUTE, True)
    return tool


def turn_essentials(services: ToolCatalogue, user_text: str, tools: list) -> set[str]:
    """
    Tools the turn itself depends on beyond the static keyword table: the keyword tools registered at run time that
    the request matches (the main-loop tools of the domain agents, the optional keyword tools) and the tools marked
    with keep_when_fitted.
    """
    names = {tool.name for tool in tools if getattr(tool, KEEP_ATTRIBUTE, False)}
    matcher = getattr(getattr(services, "tool_selector", None), "optional_keyword_tools", None)
    if callable(matcher):
        try:
            names |= set(matcher((user_text or "").lower()))
        except Exception as exc:                     # a help: the fit still keeps the static matches
            logger.debug("Run-time keyword tools not matched: %s", exc)
    return names


def requested_tools(user_text: str) -> set[str]:
    """The tools the request names (keyword matches of the tool selector): never left out."""
    from engine.agents.tool_choice.tool_selector import OPTIONAL_KEYWORD_TOOLS, compiled, keyword_tool_names

    lowered = (user_text or "").lower()
    return set(keyword_tool_names(lowered)) | {name for pattern, names in OPTIONAL_KEYWORD_TOOLS
                                               if compiled(pattern).search(lowered) for name in names}


def fixed_tokens(model: str, stable: str, dynamic: str, user_text: str) -> int:
    messages = [{"role": "system", "content": stable}, {"role": "user", "content": user_text}]
    if dynamic:
        messages.append({"role": "user", "content": dynamic})
    return call_context.prompt_tokens(model, messages)


def request_tokens(model: str, fixed: int, tools: list) -> int:
    """Tokens of the request with these tools + the smallest answer (the guard's test: above the maximum = refused)."""
    return fixed + call_context.scaled_tokens(call_context.tools_tokens([t.schema() for t in tools]), model) \
        + call_context.MIN_REPLY_TOKENS


def drop_order(tools: list, keep: set[str], relevance: dict[str, float], preferred: set[str]) -> list[str]:
    """Optional tools, least relevant first: lowest similarity, then not kept before, then the latest in the list."""
    position = {tool.name: index for index, tool in enumerate(tools)}
    optional = [tool.name for tool in tools if tool.name not in keep]
    return sorted(optional, key=lambda name: (name in preferred, relevance.get(name, float("-inf")) if relevance else 0,
                                               -position[name]))


class DefinitionsSize:
    """
    The JSON size of a list of tool definitions, kept incrementally: json.dumps of a list is "[" + the items joined
    by ", " + "]", so its length is the sum of each definition's length plus the separators. Removing or adding a
    tool is O(1) (each definition is serialised once), and tokens() equals call_context.tools_tokens of the list:
    the fit and find_tools are linear in the number of tools instead of re-serialising the list at every step.
    """

    def __init__(self, tools: list):
        self._chars = {id(tool): len(json.dumps(tool.schema(), ensure_ascii=False)) for tool in tools}
        self.total = sum(self._chars.values())
        self.count = len(tools)

    def chars(self, tool) -> int:
        if id(tool) not in self._chars:
            self._chars[id(tool)] = len(json.dumps(tool.schema(), ensure_ascii=False))
        return self._chars[id(tool)]

    def add(self, tool) -> None:
        self.total += self.chars(tool)
        self.count += 1

    def remove(self, tool) -> None:
        self.total -= self.chars(tool)
        self.count -= 1

    def tokens(self, model: str) -> int:
        """The definitions' tokens as the guard counts them (call_context.tools_tokens, learned factor applied)."""
        length = self.total + 2 * (self.count - 1) + 2 if self.count else 0
        return call_context.scaled_tokens(length // 3, model) if self.count else 0


def shrink(model: str, maximum: int | None, fixed: int, tools: list, keep: set[str],
           relevance: dict[str, float] | None = None, preferred: set[str] | None = None) -> Fit:
    """The fit of a tool list (pure): see the module docstring."""
    if not maximum or not tools:
        return Fit(tools, maximum=maximum)
    needed = request_tokens(model, fixed, tools)
    if needed <= maximum:
        return Fit(tools, maximum=maximum, needed=needed, fitted=needed)
    size = DefinitionsSize(tools)
    by_name: dict[str, list] = {}
    for tool in tools:
        by_name.setdefault(tool.name, []).append(tool)
    dropped: list[str] = []
    gone: set[str] = set()
    for name in drop_order(tools, keep, relevance or {}, preferred or set()):
        if name in gone:
            continue
        for tool in by_name.get(name, []):
            size.remove(tool)
        dropped.append(name)
        gone.add(name)
        if fixed + size.tokens(model) + call_context.MIN_REPLY_TOKENS <= maximum:
            break
    kept = [tool for tool in tools if tool.name not in gone]
    fitted = request_tokens(model, fixed, kept)
    if fitted > maximum:
        return Fit(tools, maximum=maximum, needed=needed, fitted=needed, impossible=True)
    return Fit(kept, dropped, maximum, needed, fitted, budget=ToolBudget(definitions_tokens(kept, model), set(keep)))


async def relevance_of(services: ToolCatalogue, request_text: str, tools: list) -> dict[str, float]:
    """Similarity of each tool's description to the request ({} when the selector has no embeddings)."""
    selector = getattr(services, "tool_selector", None)
    scorer = getattr(selector, "relevance", None)
    if scorer is None:
        return {}
    try:
        return await scorer(request_text, [tool.name for tool in tools])
    except Exception as exc:
        logger.debug("Tool relevance not available: %s", exc)
        return {}


async def fit_turn(services: ToolTurn, model: Any, parts: Any, user_text: str, tools: list, *, conversation_id: str | None,
                   coding: bool, essential: set[str]) -> Fit:
    """The turn's tools fitted to the model's largest context (unchanged when they fit). Never raises."""
    try:
        if not enabled(services.settings) or not getattr(model, "has_tools", False) or not tools:
            return Fit(tools)
        maximum = services.ollama.max_context(model.name)
        if not maximum:
            return Fit(tools)
        fixed = fixed_tokens(model.name, parts.stable, parts.dynamic, user_text)
        if request_tokens(model.name, fixed, tools) <= maximum:
            return Fit(tools, maximum=maximum)
        keep = minimal_names(coding, set(essential) | turn_essentials(services, user_text, tools))
        names = tuple(tool.name for tool in tools)
        key = (model.name, maximum, names)
        previous = _sticky.get(conversation_id) if conversation_id else None
        # agent.stable_tool_set (engine/agents/tool_choice/tool_stability.py): the same model and maximum are enough, a list that
        # only grew (tools enabled with find_tools, extras that alone would not be offered) keeps the reduced list
        same = previous is not None and (previous[0][:2] == key[:2] if _stable(services) else previous[0] == key)
        if same and keep & set(names) <= set(previous[1]):
            reused = [tool for tool in tools if tool.name in previous[1]]
            if request_tokens(model.name, fixed, reused) <= maximum:
                return Fit(reused, [n for n in names if n not in previous[1]], maximum,
                           request_tokens(model.name, fixed, tools), request_tokens(model.name, fixed, reused),
                           budget=ToolBudget(definitions_tokens(reused, model.name), set(keep)))
        preferred = set(previous[1]) if previous is not None else set()
        result = shrink(model.name, maximum, fixed, tools, keep, await relevance_of(services, user_text, tools),
                        preferred)
        if conversation_id and result.dropped:
            _sticky[conversation_id] = (key, tuple(tool.name for tool in result.tools))
            _sticky.move_to_end(conversation_id)
            while len(_sticky) > MAX_TRACKED_CHATS:
                _sticky.popitem(last=False)
        return result
    except Exception as exc:
        logger.debug("Tool set not fitted to the context: %s", exc)
        return Fit(tools)


def _stable(services: SettingsView) -> bool:
    from engine.agents.tool_choice.tool_stability import enabled as stable_enabled
    return stable_enabled(getattr(services, "settings", None))


def remember_turn_tools(services: SettingsView, conversation_id: str | None, names: list[str]) -> None:
    """
    find_tools in a fitted turn (agent.stable_tool_set): the turn's list after enabling becomes the chat's reduced list,
    so the next turn reuses it instead of fitting again from its own request (and leaving the enabled tools out).
    """
    if not conversation_id or not _stable(services):
        return
    previous = _sticky.get(conversation_id)
    if previous is None:
        return                                       # the turn was not fitted: nothing reduced to keep
    model, maximum = previous[0][:2]
    _sticky[conversation_id] = ((model, maximum, tuple(names)), tuple(names))
    _sticky.move_to_end(conversation_id)


def forget() -> None:
    """Tests: no sticky reduced lists."""
    _sticky.clear()


def definitions_tokens(tools: list, model: str) -> int:
    """Tokens of a list of tool definitions, as the guard counts them (learned factor applied)."""
    return call_context.scaled_tokens(call_context.tools_tokens([t.schema() for t in tools]), model)


def make_room(current: list, candidates: list, budget: ToolBudget | None, used: set[str],
              model: str) -> tuple[list, list, list]:
    """
    find_tools in a turn: (tools after enabling, tools left out to make room, candidates refused). Not a fitted turn
    (budget None): every candidate is appended (unchanged behaviour). A fitted turn: the definitions never grow past
    the fitted size (the room of the turn's messages stays the same): a candidate that does not fit takes the place of
    optional tools not used in this turn (the latest in the list first); when there are not enough, it is refused.
    """
    if budget is None:
        return list(current) + list(candidates), [], []
    tools, removed, refused = list(current), [], []
    size = DefinitionsSize(tools)                    # incremental: every definition is serialised once
    for candidate in candidates:
        size.add(candidate)
        freed = []
        removable = [t for t in reversed(tools) if t.name not in budget.keep and t.name not in used
                     and t.name not in budget.enabled]
        for victim in removable:
            if size.tokens(model) <= budget.tokens:
                break
            size.remove(victim)
            freed.append(victim)
        if size.tokens(model) > budget.tokens:
            for victim in freed:                     # refused: the list stays as it was
                size.add(victim)
            size.remove(candidate)
            refused.append(candidate)
            continue
        gone = {id(victim) for victim in freed}
        tools, removed = [t for t in tools if id(t) not in gone] + [candidate], removed + freed
        budget.enabled.add(candidate.name)
    return tools, removed, refused


def fitted_listing(listing: str, removed: list, refused: list) -> str:
    """
    The find_tools result of a turn fitted to a small context: the lines of the tools refused are dropped (they were
    NOT enabled, and their descriptions would take the very room the turn lacks), then one line names the tools
    swapped out and one the tools left off. Unchanged when nothing was removed or refused (byte-identical).
    """
    if not removed and not refused:
        return listing
    left_off = {f"- {tool.name}: " for tool in refused}
    kept = [line for line in listing.splitlines() if not line.startswith(tuple(left_off))]
    notes = []
    if removed:
        notes.append("Removed to make room (the model's context is small): " + ", ".join(t.name for t in removed))
    if refused:
        notes.append("Not enabled (the model's context has no room for their definitions): "
                     + ", ".join(t.name for t in refused))
    head = "\n".join(kept) if any(line.startswith("- ") for line in kept) else ""
    return "\n\n".join(part for part in (head, "\n".join(notes)) if part)

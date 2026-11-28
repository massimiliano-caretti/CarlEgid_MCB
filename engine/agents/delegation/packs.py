"""
Instruction packs handed to a delegated specialist (audit 2026-10-14, item 13).

The main turn gets the pack whose triggers match the user's request (engine/agents/prompts/instruction_packs.py) and
can load more with load_instructions; the six built-in specialists (coder, researcher, documents, media, computer,
email) have no load_instructions, so they used to work without the procedure the main turn followed. Now their brief
(engine/agents/delegation/brief.py, first message of the run) ends with the RELEVANT packs:

  - the pack the main turn matched on the user's request (the same match: DelegationTurn.request_text);
  - a pack the main agent loaded with load_instructions (DelegationTurn.packs), when the delegated task or the request
    matches its triggers;
  - the best pack for the delegated task itself, when its triggers match the task.

At most MAX_PACKS packs and a budget of 1/CONTEXT_SHARE of the sub-agent's context (at most MAX_CHARS characters): a
pack that does not fit is cut with a marker, the next ones are named but not included. Nothing applies (no matching
pack, no DelegationTurn, a domain or custom agent, the explorer, agent.delegation_packs false, or
agent.delegation_brief false: the task alone, as that switch promises) = the brief is byte-identical to before. Domain agents keep their own playbooks.
"""

from __future__ import annotations

import logging
from typing import Any

from engine.agents.prompts.instruction_packs import pack_section
from engine.llm.context.context_builder import CHARS_PER_TOKEN
from engine.core.service_views import AgentCatalogue

logger = logging.getLogger(__name__)

MAX_PACKS = 2
MAX_CHARS = 6000
CONTEXT_SHARE = 10
TITLE = "## Procedures from the main turn (instruction packs: follow them for this work)"


def enabled(settings: Any) -> bool:
    value = getattr(getattr(settings, "agent", None), "delegation_packs", True)
    return value.strip().lower() in ("true", "on", "yes", "1") if isinstance(value, str) else bool(value)


def relevant_packs(library: Any, task: str, turn: Any) -> list[Any]:
    """The packs that apply to this delegated task, most relevant first (see the module docstring)."""
    request = str(getattr(turn, "request_text", "") or "")
    chosen: dict[str, Any] = {}
    for pack in library.match(request) if request else []:          # what the main turn got automatically
        chosen.setdefault(pack.name, pack)
    for name in getattr(turn, "packs", None) or []:                 # loaded by the main agent
        pack = library.get(name)
        if pack is not None and (pack.matches(task) or pack.matches(request)):
            chosen.setdefault(pack.name, pack)
    for pack in library.match(task):                                # the delegated task's own procedure
        chosen.setdefault(pack.name, pack)
    return list(chosen.values())


def packs_section(task: str, turn: Any, services: AgentCatalogue, context_tokens: int | None = None) -> str:
    """The section for the brief ("" when no pack applies)."""
    library = getattr(services, "instruction_packs", None)
    if library is None or turn is None:
        return ""
    try:
        packs = relevant_packs(library, task, turn)
    except Exception as exc:                                         # a help: never a reason to fail a delegation
        logger.debug("Instruction packs not matched for the delegation: %s", exc)
        return ""
    if not packs:
        return ""
    budget = MAX_CHARS
    if context_tokens and context_tokens > 0:
        budget = min(MAX_CHARS, int(context_tokens // CONTEXT_SHARE * CHARS_PER_TOKEN))
    parts, left, skipped = [TITLE], budget - len(TITLE), []
    for pack in packs[:MAX_PACKS]:
        text = pack_section(pack)
        if left <= 200:
            skipped.append(pack.name)
            continue
        if len(text) > left:
            text = text[:left - 4].rstrip() + " […]"
        parts.append(text)
        left -= len(text) + 2
    skipped += [pack.name for pack in packs[MAX_PACKS:]]
    if skipped:
        parts.append("Also relevant but not included (context budget): " + ", ".join(skipped) + ".")
    return "\n\n".join(parts)


def with_packs(brief: str, agent: str, task: str, context: Any, services: AgentCatalogue, context_tokens: int | None) -> str:
    """The brief of a built-in specialist's run with the relevant packs appended (unchanged when none applies)."""
    from engine.agents.delegation.options import brief_enabled
    from engine.agents.specialists.specialists import SPECIALISTS

    if agent not in SPECIALISTS or not enabled(services.settings) or not brief_enabled(services.settings):
        return brief
    section = packs_section(task, getattr(context, "delegation", None), services, context_tokens)
    return f"{brief}\n\n{section}" if section else brief

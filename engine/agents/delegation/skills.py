"""
The skill handed to a delegated agent (skills with example requests: engine/memory/skill_examples.py).

The main turn meets the skill of its request; a sub-agent used to get the instruction packs only, so the agent that did
the work never saw the procedure. Its brief now ends with ONE skill, the one its own task clearly asks for:

  - when it is clear (skill_library.is_clear: the bar of a skill whose text the main prompt loads), or
  - at the lower bar of a listed skill when it is the skill the main turn is already following (DelegationTurn.skill): a
    delegated task is one step of the request, worded more narrowly.

Who gets it: the built-in specialists and the domain agents. Not the explorer (it only looks), not a custom agent (it
names its own `skills:`), not a network user, never a task that already carries a skill (a skill that runs as a
sub-agent) nor a skill's evaluation, whose run "without the skill" must be without it. The text is fenced as
instructions that change no rule, at most MAX_CHARS and 1/CONTEXT_SHARE of the sub-agent's window. Nothing applies, or
agent.delegation_packs / agent.delegation_brief off = the brief is byte-identical.
"""

from __future__ import annotations

import logging
from typing import Any

from engine.agents.delegation.packs import CONTEXT_SHARE, enabled
from engine.core.service_views import ChatContext
from engine.llm.context.context_builder import CHARS_PER_TOKEN
from engine.memory.agent_skills import SKILL_FENCE

logger = logging.getLogger(__name__)

MAX_CHARS = 3400                          # a skill body the prompt inlines (3,000) and its fence
MIN_CHARS = 600                           # a window this small has no room for a procedure
TITLE = "## Procedure for this work (skill: follow the steps that apply to your task)"
EXPLORER = "explorer"
SKILL_EVAL = "skill-eval"                 # IsolatedRun.kind of engine/memory/skill_evals/executor.py


async def skill_section(task: str, context: Any, services: ChatContext, context_tokens: int | None) -> str:
    """The section for the brief ("" when no skill applies)."""
    from engine.memory import agent_skills
    from engine.memory.skill_library import is_clear, skill_code_block

    budget = MAX_CHARS
    if context_tokens and context_tokens > 0:
        budget = min(MAX_CHARS, int(context_tokens // CONTEXT_SHARE * CHARS_PER_TOKEN))
    if budget < MIN_CHARS:
        return ""
    followed = str(getattr(getattr(context, "delegation", None), "skill", "") or "")
    skill = await agent_skills.clear_match(services, task, getattr(context, "project_root", None),
                                           bool(getattr(context, "restricted", False)),
                                           accept=lambda found: is_clear(found)
                                           or found["name"] == followed)
    if skill is None:
        return ""
    room = budget - len(TITLE) - len(skill_code_block({**skill, "code": ""})) - 60       # 60: the line that says "cut"
    body = str(skill.get("code") or "")
    if room < MIN_CHARS // 2:
        return ""
    if len(body) > room:
        body = body[:room].rstrip() + "\n[... read the SKILL.md file for the rest]"
    return f"{TITLE}\n{skill_code_block({**skill, 'code': body})}"


async def with_skill(brief: str, agent: str, task: str, context: Any, services: ChatContext, context_tokens: int | None,
                     custom: bool = False, run_kind: str = "") -> str:
    """The brief of a sub-agent's run with the skill of its task appended (unchanged when none applies)."""
    from engine.agents.delegation.options import brief_enabled

    if custom or agent == EXPLORER or run_kind == SKILL_EVAL or SKILL_FENCE in task:
        return brief
    if not enabled(services.settings) or not brief_enabled(services.settings):
        return brief
    try:
        section = await skill_section(task, context, services, context_tokens)
    except Exception as exc:                          # a help: never a reason to fail a delegation
        logger.info("Skill not matched for the delegation: %s", exc)
        return brief
    return f"{brief}\n\n{section}" if section else brief

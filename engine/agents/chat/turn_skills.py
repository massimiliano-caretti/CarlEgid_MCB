"""
The skills of a chat turn (engine/memory/agent_skills.py, engine/memory/skill_library.py).

A complex task searches them all, as before. Any other turn used to look for none: measured on 60 requests that name a
job a skill covers (2026-12-29), the automatic effort judged 43 of them "fast" and 14 complex, so most jobs never met
their procedure. Such a turn now gets the ONE skill whose example requests clearly match (agent_skills.clear_match,
the inline bar), and nothing otherwise: an ordinary turn's prompt is byte-identical.

A procedure has several steps and "fast" stops at 8 without thinking: an AUTOMATIC fast effort becomes normal when a
skill clearly matches. An effort the user chose, or /fast, stays.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from engine.agents.chat.turn_phases.state import TurnState
from engine.memory import agent_skills

logger = logging.getLogger(__name__)


async def _clear_match(turn: TurnState, project_root: Path | None) -> dict[str, Any] | None:
    request = turn.request
    if request.freeze_memory or turn.desk_turn is not None:
        return None
    try:
        return await agent_skills.clear_match(turn.services, turn.user_text, project_root, request.restricted)
    except Exception as exc:                          # a help: never a reason to fail a turn
        logger.info("Skills not matched for the turn: %s", exc)
        return None


async def raise_effort(turn: TurnState, project_root: Path | None) -> None:
    """An automatic "fast" effort becomes "normal" when the request clearly asks for a skill's job."""
    request = turn.request
    if turn.effort_decision is None or request.effort != "fast" or getattr(request, "fast_mode", False):
        return
    match = await _clear_match(turn, project_root)
    if match is None:
        return
    request.effort = "normal"
    if turn.recorder is not None:
        turn.recorder.decision("skill_effort", "automatic fast effort raised to normal: a skill has a procedure for this",
                               effort="normal", was="fast", skill=match["name"])


async def relevant(turn: TurnState) -> list[dict[str, Any]]:
    """The learned skills and the skill folders of the turn, best first."""
    request, services = turn.request, turn.services
    if request.freeze_memory:
        return []
    if not turn.complex_task:
        match = None if turn.fast else await _clear_match(turn, turn.project_root)
        return [match] if match else []
    found = await services.skills.search(turn.user_text, request.user_id) if services.skills else []
    # Portable SKILL.md folders of the project / home (agent.portable_skills): only the relevant ones,
    # name + description; no folder = `found` unchanged (engine/memory/agent_skills.py)
    return await agent_skills.with_agent_skills(services, found, turn.user_text, turn.project_root, request.restricted)

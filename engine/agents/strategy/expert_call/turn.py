"""Sessions per chat, the turn start, the final review and the selection among attempts."""

from __future__ import annotations

import re
from collections import OrderedDict
from typing import Any

from engine.core import service_views
from engine.core.i18n import msg

from engine.agents.strategy.expert_call.config import (
    ESCALATION, MAX_SESSIONS, PLANNER, REVIEWER, REVIEWER_SYSTEM, REVIEW_NOTE, SELECTION, configuration, logger,
    trigger_allowed,
)
from engine.agents.strategy.expert_call.session import ExpertSession


# --------------------------------------------------------------------------- #
# Turn start and the selection among attempts
# --------------------------------------------------------------------------- #


_sessions: "OrderedDict[str, ExpertSession]" = OrderedDict()


def session_for(services: service_views.PermissionsSandbox, request: Any, request_text: str, emit,
                conversation_id: str | None = None) -> ExpertSession | None:
    """The turn's session, or None: off, not configured, or not the owner's turn (nothing is ever sent)."""
    conversation_id = conversation_id or getattr(request, "conversation_id", "") or ""
    _sessions.pop(conversation_id, None)                   # never the previous turn's session
    usable, reason = configuration(services.settings)
    if not usable:
        if reason != "off":
            logger.info("Expert calls on but not usable: %s", reason)
        return None
    if getattr(request, "restricted", False):
        return None                                        # users connected from the network: never
    session = ExpertSession(services, conversation_id, request_text, emit)
    if conversation_id:
        _sessions[conversation_id] = session
        _sessions.move_to_end(conversation_id)
        while len(_sessions) > MAX_SESSIONS:
            _sessions.popitem(last=False)
    return session


def current(conversation_id: str | None) -> ExpertSession | None:
    return _sessions.get(conversation_id or "")


async def pick_between(context: Any, record: Any, first: Any, second: Any) -> int | None:
    """
    Final selection among attempts (arena / best-of-N) when the local pairwise judge could not decide: the expert
    compares the two best diffs. Returns the winning attempt number, None without a session / budget / clear answer.
    """
    session = current(getattr(context, "conversation_id", None))
    if session is None or not session.remaining or not trigger_allowed(session.services.settings, SELECTION):
        return None
    model = session.roles.get(REVIEWER) or session.model            # the reviewer role decides when mapped
    if not model:
        return None
    try:
        from engine.agents.specialists.arena_runner import MAX_JUDGE_DIFF_CHARS, PAIRWISE_PROMPT, _facts

        prompt = PAIRWISE_PROMPT.format(task=str(record.task)[:3000], facts_a=_facts(first), facts_b=_facts(second),
                                        diff_a=first.diff[:MAX_JUDGE_DIFF_CHARS // 2],
                                        diff_b=second.diff[:MAX_JUDGE_DIFF_CHARS // 2])
        reply = await session.ask(SELECTION, f"attempts {first.number} and {second.number}", prompt,
                                  system=REVIEWER_SYSTEM, model=model,
                                  role=REVIEWER if session.roles.get(REVIEWER) else ESCALATION)
        found = re.search(r"WINNER:\s*\**\s*([AB])\b", reply or "", re.IGNORECASE)
        if not found:
            return None
        winner = first.number if found.group(1).upper() == "A" else second.number
        reason = re.search(r"REASON:\s*(.+)", reply, re.IGNORECASE)
        record.pairwise = {"a": first.number, "b": second.number, "winner": winner, "expert": model,
                           "reason": (reason.group(1) if reason else "").strip()[:300]}
        return winner
    except Exception as exc:
        logger.warning("Expert selection skipped: %s", exc)
        return None


async def start_of_turn(session: ExpertSession | None, loop: Any, project_root: Any) -> None:
    """Chat turn, before the first step: the planner role (when mapped) adds its plan as a step note."""
    if session is not None and session.roles.get(PLANNER):
        await session.plan(loop, project_root)


async def final_review(session: ExpertSession | None, loop: Any, tool_context: Any, final_text: str) -> str:
    """
    Chat turn, after the local verification: the reviewer role (when mapped) reviews the diff; real problems go back
    to the local model as a note with ONE fix round. Returns the final text (unchanged without a session / problems).
    """
    if session is None or not session.roles.get(REVIEWER) or getattr(loop, "closed_by_system", False):
        return final_text
    if not getattr(loop, "modified_files", None):
        return final_text
    problems = await session.review(loop, tool_context, final_text)
    if not problems:
        return final_text
    await session._status(msg("The remote reviewer found something to fix, correcting it..."))
    loop.add_note(REVIEW_NOTE.format(model=session.roles[REVIEWER], problems="\n".join(f"- {p}" for p in problems)))
    return await loop.run()

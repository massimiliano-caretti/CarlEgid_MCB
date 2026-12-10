"""
PC-8 part C: what a careful engineer shows with a coding delivery, added to the proof of the turn.

attach() is the coordinator's hook right after the proof and its environment (engine/agents/review/coordinator.py,
finish_coding_turn): each part writes one key of card["proof"], so the delivery report and Run details show it under
"Proof" (interface/js/components/proof_evidence.js) and the run part "proof" keeps it:

  reproduction     PC-8.6, agent.bug_reproducer_first (off): the bug's reproduction before and after the fix
                   (bug_reproduction.py)
  targeted_checks  PC-8.7, agent.targeted_checks (off): the checks on the callers and contracts the patch can break
                   (targeted_checks.py); the result of the end gate when the code did not change since, else run now
  tests_edited     PC-8.7, agent.tests_edited_notice (on, report only): the existing tests the agent edited and why
                   (tests_edited.py)
  frontend_qa      PC-8.14, agent.frontend_qa (off): a frontend change's user path in the browser before and after,
                   with the console errors and the screenshots (frontend_qa.py)

end_gate() is called by the final verification's turn-end gate (loop_hooks.turn_end_gate) when nothing blocks: with
agent.targeted_checks on it runs the targeted checks and, ONCE per turn, gives the agent their problems and the
question about edited tests that have no reason yet (True = the agent goes on with that note).

Each part is an extra: a failure is logged and leaves the card as it was.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


def _settings(context: Any) -> Any:
    return getattr(getattr(context, "services", None), "settings", None)


def _request(loop: Any) -> str:
    return str(getattr(loop, "echo_request", "") or getattr(loop, "_request_text", "") or "")


async def end_gate(loop: Any, session: Any) -> bool:
    """PC-8.7 at the end of the turn (module docstring); never raises."""
    from engine.coding.verification import targeted_checks, tests_edited

    context = getattr(loop, "_ctx", None)
    if session is None or not targeted_checks.enabled(_settings(context)):
        return False
    try:
        result = await targeted_checks.run(session, _request(loop))
        loop.targeted_checks = result
        if getattr(loop, "_targeted_noted", False):
            return False
        notes = [targeted_checks.note(result)]
        if tests_edited.enabled(_settings(context)):
            rows = tests_edited.rows(session, tests_edited.turn_texts(context), _request(loop))
            question = tests_edited.question(rows)
            notes.append(question)
            loop.tests_edited_asked = [row["file"] for row in rows if not row["reason"]] if question else []
        text = "\n\n".join(note for note in notes if note)
        if not text:
            return False
        loop._targeted_noted = True
        loop.add_note(text)
        return True
    except Exception as exc:                          # an extra: the turn ends as it would have
        logger.warning("Targeted checks not run: %s", exc, exc_info=True)
        return False


async def _targeted(proof: dict, session: Any, context: Any, loop: Any) -> None:
    from engine.coding.verification import targeted_checks

    if not targeted_checks.enabled(_settings(context)):
        return
    result = getattr(loop, "targeted_checks", None)
    if session is not None and (not result or result.get("generation") != session.generation):
        result = await targeted_checks.run(session, _request(loop))
    if result:
        proof["targeted_checks"] = result


async def _tests_edited(proof: dict, session: Any, context: Any, loop: Any) -> None:
    from engine.coding.verification import tests_edited

    if not tests_edited.enabled(_settings(context)):
        return
    rows = tests_edited.rows(session, tests_edited.turn_texts(context), _request(loop))
    asked = set(getattr(loop, "tests_edited_asked", None) or [])
    for row in rows:
        row["asked"] = row["file"] in asked
        if row["asked"] and row["reason"]:
            row["reason_source"] = "asked"
    if rows:
        proof["tests_edited"] = rows


async def attach(card: dict, session: Any, context: Any, loop: Any) -> None:
    """The parts of the delivery's evidence that are switched on, written into card["proof"]."""
    proof = card.get("proof")
    if not isinstance(proof, dict):
        return
    from engine.coding.verification import bug_reproduction, frontend_qa

    for name, part in (("reproduction", bug_reproduction.attach), ("targeted checks", _targeted),
                       ("tests edited", _tests_edited), ("frontend QA", frontend_qa.attach)):
        try:
            await part(proof, session, context, loop)
        except Exception as exc:                      # an extra: the card stays as it was
            logger.warning("Delivery evidence %s not added: %s", name, exc, exc_info=True)
    recorder = getattr(loop, "task_recorder", None)
    if recorder is not None:
        recorder.set_part("proof", proof)


__all__ = ["attach", "end_gate"]

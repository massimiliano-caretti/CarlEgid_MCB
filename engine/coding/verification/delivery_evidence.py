"""
PC-8 part C: what a careful engineer shows with a coding delivery, added to the proof of the turn.

attach() is the coordinator's hook right after the proof and its environment (engine/agents/review/coordinator.py,
finish_coding_turn): each part writes one key of card["proof"], so the delivery report and Run details show it under
"Proof" (interface/js/components/proof_evidence.js) and the run part "proof" keeps it:

  reproduction   PC-8.6, agent.bug_reproducer_first (off): the bug's reproduction before and after the fix
                 (bug_reproduction.py)

Each part is an extra: a failure is logged and leaves the card as it was.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


async def attach(card: dict, session: Any, context: Any, loop: Any) -> None:
    """The parts of the delivery's evidence that are switched on, written into card["proof"]."""
    proof = card.get("proof")
    if not isinstance(proof, dict):
        return
    from engine.coding.verification import bug_reproduction

    for name, part in (("reproduction", bug_reproduction.attach),):
        try:
            await part(proof, session, context, loop)
        except Exception as exc:                      # an extra: the card stays as it was
            logger.warning("Delivery evidence %s not added: %s", name, exc, exc_info=True)
    recorder = getattr(loop, "task_recorder", None)
    if recorder is not None:
        recorder.set_part("proof", proof)


__all__ = ["attach"]

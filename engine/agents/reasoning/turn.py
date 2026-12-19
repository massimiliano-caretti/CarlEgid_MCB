"""
The reasoning layer's one entry point in a turn (engine/agents/loop/prompting.py, right after the Intent Contract of
a turn with the intent side question is built): when the side question asked for the problem's structure (RSN-1:
reasoning.problem_structure on and the turn hard), the STRUCTURE line is schema-checked and joins the contract; what
happened is recorded (exposure.py). Nothing runs on any other turn: no prompt, note or state changes.
"""

from __future__ import annotations

import logging
from typing import Any

from engine.agents.reasoning.exposure import INVALID, VALID, Exposure

logger = logging.getLogger(__name__)
FIELD = "structure"                              # the side question's fields key (requirements.extract_requirements)


def after_contract(loop: Any, fields: dict | None) -> Exposure | None:
    """The structure asked by the side question, checked and attached to loop.intent (None: it was not asked)."""
    if not fields or FIELD not in fields:
        return None
    from engine.agents.reasoning import representation

    exposure = Exposure(hard=True, structure_requested=True)
    structure, errors = representation.parse(fields.get(FIELD))
    exposure.structure_errors = errors[:8]
    contract = getattr(loop, "intent", None)
    if structure is not None:
        exposure.structure_status, exposure.features = VALID, structure.features()
        if contract is not None:
            contract.structure = structure
    elif fields.get(FIELD) is not None:
        exposure.structure_status = INVALID
    loop.reasoning_exposure = exposure
    trace = getattr(loop, "_trace", None)
    if trace is not None:
        try:
            trace.event("reasoning", exposure.line(), problem=False, **exposure.to_dict())
        except Exception as exc:                       # the trace is a record, never a reason to fail the turn
            logger.debug("Reasoning event not recorded: %s", exc)
    return exposure

"""
The reasoning layer's one entry point in a turn (engine/agents/loop/prompting.py, right after the Intent Contract of
a turn with the intent side question is built): when the side question asked for the problem's structure (RSN-1:
reasoning.problem_structure on and the turn hard), the STRUCTURE line is schema-checked and joins the contract; what
happened is recorded (exposure.py). With reasoning.method_hints on too, the structure is matched against the method
library (RSN-2, methods/matcher.py) and the one admissible method goes to the single hint slot. With
reasoning.subtask_memory on, the active subtask experiences (RSN-8, experience/retrieve.py) are retrieved by the same
structure and the subtask's intent; one takes the slot only when no method did (the precedence rule, recorded). Nothing
runs on any other turn: no prompt, note or state changes.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from engine.agents.reasoning.exposure import INVALID, VALID, Exposure

logger = logging.getLogger(__name__)
FIELD = "structure"                              # the side question's fields key (requirements.extract_requirements)


def _setting(loop: Any, name: str) -> bool:
    reasoning = getattr(getattr(getattr(loop, "_services", None), "settings", None), "reasoning", None)
    return getattr(reasoning, name, False) is True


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
            if _setting(loop, "method_hints"):             # RSN-2: the method library, one optional hint
                from engine.agents.reasoning.methods import matcher

                matcher.apply(contract, structure, exposure)
            if _setting(loop, "subtask_memory"):           # RSN-8: one verified subtask experience, after the method
                from engine.agents.reasoning.experience import retrieve

                retrieve.apply_turn(loop, contract, structure, exposure)
    elif fields.get(FIELD) is not None:
        exposure.structure_status = INVALID
    loop.reasoning_exposure = exposure
    trace = getattr(loop, "_trace", None)
    if trace is not None:
        try:
            record = exposure.to_dict()                    # whole, as one string too: the run's task events keep only
            trace.event("reasoning", exposure.line(), problem=False,   # flat fields (the lab's run records read it)
                        record=json.dumps(record, sort_keys=True, default=str), **record)
        except Exception as exc:                       # the trace is a record, never a reason to fail the turn
            logger.debug("Reasoning event not recorded: %s", exc)
    return exposure

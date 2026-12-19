"""
The reasoning layer's one entry point in a turn (engine/agents/loop/prompting.py, right after the Intent Contract of
a turn with the intent side question is built: after_contract_async): when the side question asked for the problem's
structure (RSN-1: reasoning.problem_structure on and the turn hard), the STRUCTURE line is schema-checked and joins the
contract; what happened is recorded (exposure.py). With reasoning.method_hints on too, the structure is matched against
the method library (RSN-2, methods/matcher.py) and the one admissible method goes to the single hint slot. With
reasoning.subtask_memory on, the active subtask experiences (RSN-8, experience/retrieve.py) are retrieved by the same
structure and the subtask's intent. With reasoning.simulation on, an admissible card's solver runs in the sandbox on
the problem's numbers (RSN-3, simulation.py); with reasoning.rule_induction, the request's input -> output examples
give a rule verified on all of them (RSN-4, rules.py); with reasoning.backward_planning, the precondition order from
the goal back to what exists (RSN-5, backward.py); with reasoning.assistant_model, a small CPU model's hint, asked
only while the slot is free (RSN-10, assistant.py). Every candidate meets the slot's precedence rule (slot.py);
the losers are recorded as suppressed, never sent. Last, with reasoning.method_ranker, the learned chooser may exchange
the slot's method or experience hint for another admissible one or for silence (RSN-M4, ranker/choose.py; D on any
fallback). Nothing runs on any other turn: no prompt, note or state changes.

after_contract() is the synchronous part (no sandbox, no network); after_contract_async() adds the items that wait on
a process or a server, then records the turn (exposure, the hint's delivery under the note's budget, the trace event).
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any

from engine.agents.reasoning.exposure import INVALID, VALID, Exposure

logger = logging.getLogger(__name__)
FIELD = "structure"                              # the side question's fields key (requirements.extract_requirements)


def _setting(loop: Any, name: str) -> bool:
    reasoning = getattr(getattr(getattr(loop, "_services", None), "settings", None), "reasoning", None)
    return getattr(reasoning, name, False) is True


def timed(exposure: Exposure, item: str, started: float) -> None:
    """The item's time on the turn path, in ms (added when an item runs twice)."""
    exposure.item_ms[item] = round(exposure.item_ms.get(item, 0.0) + (time.perf_counter() - started) * 1000, 3)


def asks(loop: Any, request_text: str) -> dict[str, bool]:
    """The side question's extra lines on this turn: the STRUCTURE line (RSN-1) and, with reasoning.rule_induction and
    input -> output examples in the request, the RULE line (RSN-4: the model's candidate programs)."""
    from engine.agents.reasoning import representation

    found = {"structure": representation.wanted(loop)}
    if found["structure"] and _setting(loop, "rule_induction"):
        from engine.agents.intent.detectors import examples_of

        if examples_of(request_text):
            found["rule"] = True
    return found


# --------------------------------------------------------------------------- #
# The synchronous part: structure, method, rule, plan, experience
# --------------------------------------------------------------------------- #

def _structured(loop: Any, fields: dict | None) -> tuple[Exposure | None, Any]:
    if not fields or FIELD not in fields:
        return None, None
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

                started = time.perf_counter()
                matcher.apply(contract, structure, exposure)
                timed(exposure, "method", started)
            if _setting(loop, "rule_induction") and contract.examples:      # RSN-4: a rule verified on the examples
                from engine.agents.reasoning import rules

                started = time.perf_counter()
                rules.apply(contract, fields.get("rule"), exposure)
                timed(exposure, "rule", started)
            if _setting(loop, "backward_planning"):        # RSN-5: the precondition order from the goal back
                from engine.agents.reasoning import backward

                started = time.perf_counter()
                backward.apply(contract, structure, exposure)
                timed(exposure, "plan", started)
            if _setting(loop, "subtask_memory"):           # RSN-8: one verified subtask experience
                from engine.agents.reasoning.experience import retrieve

                retrieve.apply_turn(loop, contract, structure, exposure)
    elif fields.get(FIELD) is not None:
        exposure.structure_status = INVALID
    loop.reasoning_exposure = exposure
    return exposure, structure


def _record(loop: Any, exposure: Exposure) -> None:
    """The hint's delivery under the note's budget (RSN-M1) and the turn trace's one "reasoning" event."""
    from engine.agents.reasoning import slot

    contract = getattr(loop, "intent", None)
    budget = getattr(loop, "_intent_budget", None)
    if exposure.hint_sent and contract is not None:
        from engine.agents.intent.contract import DEFAULT_NOTE_TOKENS

        exposure.hint_delivered = slot.delivered(contract, budget() if callable(budget) else DEFAULT_NOTE_TOKENS)
    trace = getattr(loop, "_trace", None)
    if trace is not None:
        try:
            record = exposure.to_dict()                    # whole, as one string too: the run's task events keep only
            trace.event("reasoning", exposure.line(), problem=False,   # flat fields (the lab's run records read it)
                        record=json.dumps(record, sort_keys=True, default=str), **record)
        except Exception as exc:                       # the trace is a record, never a reason to fail the turn
            logger.debug("Reasoning event not recorded: %s", exc)


def _rank(loop: Any, exposure: Exposure, structure: Any) -> None:
    """RSN-M4: the learned chooser, last at the slot (off: not even imported)."""
    if structure is not None and _setting(loop, "method_ranker"):
        from engine.agents.reasoning.ranker import choose

        choose.apply_turn(loop, exposure)


def after_contract(loop: Any, fields: dict | None) -> Exposure | None:
    """The structure asked by the side question, checked and attached to loop.intent (None: it was not asked)."""
    exposure, structure = _structured(loop, fields)
    if exposure is not None:
        _rank(loop, exposure, structure)
        _record(loop, exposure)
    return exposure


# --------------------------------------------------------------------------- #
# The turn's entry point
# --------------------------------------------------------------------------- #

async def after_contract_async(loop: Any, fields: dict | None) -> Exposure | None:
    """after_contract, then the items that wait on a sandbox or a server; the record last (it sees them all)."""
    exposure, structure = _structured(loop, fields)
    if exposure is None:
        return None
    contract = getattr(loop, "intent", None)
    if structure is not None and contract is not None:
        if _setting(loop, "simulation"):                   # RSN-3: the method's solver run on the problem's numbers
            from engine.agents.reasoning import simulation

            await simulation.apply_turn(loop, contract, structure, exposure)
        if _setting(loop, "assistant_model"):              # RSN-10: a small CPU model's hint, only into a free slot
            from engine.agents.reasoning import assistant

            await assistant.apply_turn(loop, contract, structure, exposure)
    _rank(loop, exposure, structure)
    _record(loop, exposure)
    return exposure

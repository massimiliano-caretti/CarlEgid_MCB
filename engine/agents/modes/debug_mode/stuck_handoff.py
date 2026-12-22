"""
The stuck decision of a debugging investigation, handed to the repeat counters (agent.debug_stuck_handoff: off | auto
= size class small | on; off until a GPU run). Study docs/research/2026-12-22-beat-openhands-study.md, item 7.

A probe (a print-only debug script, engine/coding/strategies/probe_scripts.py) is never progress, so three steps of
a varied investigation bring the stuck counter's "step back: do NOT try a variation" (engine/agents/loop/progress.py)
in the middle of the debugging protocol's own INSTRUMENT stage, which asks for probes. Night trial v2/03, CALL 11: the
model had just seen the two orders get the same id; the step back sent it to a wrong lead. OpenHands' stuck detector
reacts only to repeats (identical actions, identical errors), never to a varied investigation.

With the setting on, while the protocol is in HYPOTHESES or INSTRUMENT and no fix is in yet, a step without progress
in which a probe RAN (none was refused) is neutral for the stuck counter: neither progress nor a step without it.
Probing stays bounded by the repeat-based counters, which are unchanged: the probe counter's nudge (2 in a row) and cap
(3: the next probe is refused, and a step with a refusal counts again), the identical-call note, the persistent-error
trigger of the attempts log; and by NEUTRAL_PER_TURN neutral steps per turn at most.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from engine.agents.modes.debug_mode.detection import HYPOTHESIZE, INSTRUMENT

logger = logging.getLogger(__name__)

SETTING = "debug_stuck_handoff"
NEUTRAL_PER_TURN = 4               # neutral steps per turn at most: then the stuck counter decides again
INVESTIGATION_STAGES = frozenset({HYPOTHESIZE, INSTRUMENT})


@dataclass
class _State:
    runs: int = 0                  # the probe counter's run at the previous step boundary
    refusals: int = 0              # its refusals at the previous step boundary
    neutral: int = 0               # neutral steps given in the turn


def _state(loop) -> _State | None:
    """The turn's state when the setting is on for its coding turn (decided once per loop); None when off."""
    cached = loop.__dict__.get("_stuck_handoff") if hasattr(loop, "__dict__") else None
    if cached is not None:
        return cached or None
    state: _State | bool = False
    config = getattr(loop, "_config", None)
    try:
        if config is not None and getattr(config, "coding", False):
            from engine.agents.strategy.strategy_overrides import agent_of
            from engine.llm.catalogue.model_profile import on_for_size
            settings = getattr(getattr(loop, "_services", None), "settings", None)
            if on_for_size(agent_of(settings), SETTING, getattr(config, "model", None), "off"):
                state = _State()
    except Exception as exc:                               # a help: off on any doubt
        logger.debug("debug_stuck_handoff not read: %s", exc)
    try:
        loop._stuck_handoff = state
    except Exception:
        pass
    return state or None


def investigating(debug) -> bool:
    """The protocol is active, in its HYPOTHESES or INSTRUMENT stage, with no fix applied yet."""
    protocol = getattr(debug, "protocol", None)
    return bool(debug is not None and getattr(debug, "active", False) and protocol is not None
                and getattr(protocol, "stage", "") in INVESTIGATION_STAGES and not getattr(protocol, "fixed_files", None))


def neutral(loop) -> bool:
    """
    At the end of a step, before the stuck counter moves: True when this step must not count (the setting is on, the
    step made no progress, a probe ran in it and none was refused, the protocol is investigating, and the turn has
    neutral steps left). The probe counter's marks are read at every call, so a step is judged on its own calls.
    """
    state = _state(loop)
    probes = getattr(loop, "probes", None)
    if state is None or probes is None or not getattr(probes, "cap", 0):
        return False
    runs, refusals = int(getattr(probes, "run", 0)), int(getattr(probes, "refusals", 0))
    ran, refused = runs > state.runs, refusals > state.refusals
    state.runs, state.refusals = runs, refusals
    if (getattr(loop, "_step_progress", False) or not ran or refused or state.neutral >= NEUTRAL_PER_TURN
            or not investigating(getattr(loop, "debug", None))):
        return False
    state.neutral += 1
    trace = getattr(loop, "_trace", None)
    if trace is not None:
        trace.event("stuck_handoff", f"probe step {state.neutral} of the investigation: not counted as stuck "
                                     f"(the probe counter decides: {runs} in a row, cap {probes.cap})", problem=False)
    return True


__all__ = ["INVESTIGATION_STAGES", "NEUTRAL_PER_TURN", "investigating", "neutral"]

"""
Automatic delegation only when the Agent Gate is CERTAIN enough (owner decision of 2026-10-14).

agent.gate_auto_delegate lets CarlEgid delegate a tier-A agent as the first move of a turn (agent_gate.open_turn,
the harness's own tool path). This module decides whether a tier-A match is certain enough for that move, so the
move happens only in the cases measured as safe:
  - its certainty (0-1, from the source that made the match tier A) reaches agent.gate_auto_certainty;
  - never for a network user (request.restricted): their turns keep the offer and the model decides;
  - never in a coding turn, unless the agent is a coding agent (the computing family of the domain agents,
    engine/domains/computing: julia, security, sysadmin; and the built-in coder): checked at loop time, where the
    turn's coding flag is known (AgentConfig.coding);
  - never on a probable source (similarity, learned, autonomous: they never make tier A), so never on a near miss,
    which the deterministic routing does not offer at all (tests/support/routing_corpus NEAR_MISS).
Certainty of a tier-A match by its source (CERTAINTY):
  an explicit request naming one agent ("@name", "usa l'agente di ...")    1.0
  an explicit request for "an agent" that one deterministic candidate fits  0.9
  a file whose format one agent owns                                         0.9
  an owned result on triggers: 0.6 + 0.1 per distinct trigger (a phrase of several words is one trigger), at most 1.0
The default threshold 0.9 lets through the explicit requests, the single-owner files and an owned result matched by 3
or more distinct triggers; a match below it stays tier A with its offer and directive line as before, and the record
says why it did not move ("not automatic: certainty 0.80 < 0.90"). Measured offline by
`python scripts/eval/run_delegation_eval.py --offline` (automatic precision / recall, false automatic delegations on the
near misses and the conversation cases, the gate's time per case).

Prompt-cache contract: nothing here changes a prompt. A turn that is not delegated automatically is byte-identical
to the offers alone; the automatic move is the gate's existing first move (the harness call and FIRST_MOVE_NOTE).
"""

from __future__ import annotations

from typing import Any

from engine.domains.framework.on_demand import R_FILE, R_MENTION, R_NAMED, R_TRIGGER

DEFAULT_CERTAINTY = 0.9
CERTAINTY = {"named": 1.0, "explicit": 0.9, "file": 0.9, "trigger_base": 0.6, "per_trigger": 0.1}
CODING_FAMILY = "engine.domains.computing."             # the domain agents that are coding agents
CODING_BUILTINS = frozenset({"coder"})                    # the built-in specialist of coding
NOT_AUTOMATIC = "not automatic: "


def threshold(settings: Any) -> float:
    """agent.gate_auto_certainty, within 0-1 (a wrong value = the default)."""
    value = getattr(getattr(settings, "agent", None), "gate_auto_certainty", DEFAULT_CERTAINTY)
    try:
        return min(1.0, max(0.0, float(value)))
    except (TypeError, ValueError):
        return DEFAULT_CERTAINTY


def certainty(record: Any) -> float:
    """How certain the record's tier-A match is (0 = no tier-A match), by the source of the chosen offer."""
    offer = next((o for o in getattr(record, "candidates", None) or [] if o.name == record.chosen), None)
    if offer is None:
        return 0.0
    if offer.reason in (R_MENTION, R_NAMED):
        return CERTAINTY["named"]
    if record.explicit:
        return CERTAINTY["explicit"]
    if offer.reason == R_FILE:
        return CERTAINTY["file"]
    if offer.reason == R_TRIGGER:
        hits = max(1, int(offer.strength or 0))
        return min(1.0, round(CERTAINTY["trigger_base"] + CERTAINTY["per_trigger"] * hits, 2))
    return 0.0


def auto_allowed(record: Any, request: Any, settings: Any) -> bool:
    """
    A tier-A record (auto delegation on) may move by itself: certain enough and not a network user's turn. Sets
    record.certainty; a refusal is added to record.reasons.
    """
    record.certainty = certainty(record)
    bar = threshold(settings)
    held = []
    if record.certainty < bar:
        held.append(f"certainty {record.certainty:.2f} < {bar:.2f}")
    if getattr(request, "restricted", False):
        held.append("network user")
    if held:
        record.reasons.append(NOT_AUTOMATIC + ", ".join(held))
    return not held


def coding_agents() -> frozenset[str]:
    """The agents a coding turn may delegate to by itself: the computing family and the built-in coder."""
    from engine.domains.framework import registry
    from engine.domains.framework.manifests import module_of

    names = set(CODING_BUILTINS)
    for agent in registry.manifests():                    # the files: no agent.py imported (I217 M2 f)
        if (module_of(agent.name) or "").startswith(CODING_FAMILY):
            names.add(agent.name)
    return frozenset(names)


def coding_hold(loop: Any, record: Any) -> str:
    """At the first move: "coding turn" when the turn is coding and the agent is not a coding agent ("" = it may)."""
    if not getattr(getattr(loop, "_config", None), "coding", False) or record.chosen in coding_agents():
        return ""
    record.auto = False
    record.reasons.append(NOT_AUTOMATIC + "coding turn")
    return "coding turn"

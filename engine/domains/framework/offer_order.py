"""
The order of the agents offered in a turn (the Agent Gate, agent_gate.gather): a small model usually delegates to the
FIRST one.

Found live 2026-10-23: "spiegami l'idea dello schema, usa gli agenti" (whiteboard photos of a graph neural network)
offered bioinformatics, chemistry, mlresearch in that order: bioinformatics was a "topic" of HER previous answer
(read as the request's context), which had tied his GNN diagram to his FTIR project, and the model took it.

  without context   mentions, files, named, topics, triggers (more distinct triggers first), similarity, as before
  with context      the offers the request ITSELF supports first, in that same order; then the ones only the context
                    supports, by their trigger hits in the context (a topic word of the last answer is one weak hint)
"""

from __future__ import annotations

from engine.domains.framework import on_demand
from engine.domains.framework.on_demand import REASON_ORDER


def ordered(offers: list, text: str, context: str, files: list | None, candidates: list) -> list:
    if not context:
        return sorted(offers, key=lambda o: (REASON_ORDER[o.reason], -o.strength, -(o.score or 0.0)))
    from engine.domains.framework.playbooks import detect_domains

    by_name = {candidate.name: candidate for candidate in candidates}
    own_topics = set(on_demand.topic_candidates(detect_domains(text, list(files or [])), candidates))

    def own(offer) -> bool:
        if offer.reason == on_demand.R_TOPIC:
            return offer.name in own_topics
        if offer.reason == on_demand.R_TRIGGER:
            return bool(on_demand.trigger_hits(by_name[offer.name], text))
        return offer.reason != on_demand.R_SIMILARITY

    def context_hits(offer) -> int:
        return len(on_demand.trigger_hits(by_name[offer.name], context)) if offer.name in by_name else 0

    return sorted(offers, key=lambda o: (0, REASON_ORDER[o.reason], -o.strength, -(o.score or 0.0)) if own(o)
                  else (1, -context_hits(o), REASON_ORDER[o.reason], -(o.score or 0.0)))

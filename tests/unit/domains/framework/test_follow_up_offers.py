"""
A short follow-up about something already in the chat reads the last answer for the agent offer (found live
2026-10-23: whiteboard photos of a graph neural network; "Che idea vedi?" / "descrivi l'idea compreso le sigle"
offered no agent, the topic being in the pictures and in her previous answer, and she invented the acronyms).
"""

from __future__ import annotations

import asyncio

from engine.domains.framework import on_demand
from engine.domains.framework import registry as domain_registry
from engine.domains.framework.agent_gate import gather
from engine.domains.framework.playbooks import detect_domains

ANSWER = ("Vediamo un flusso di dati che diventa un grafo a quattro nodi, con l'etichetta GNN (probabilmente Graph Neural "
          "Network): un approccio tipico del machine learning con reti neurali su grafi.")


def _chat(services, *exchanges):
    cid = services.conversations.create_conversation(title="t")["id"]
    for role, text in exchanges:
        services.conversations.add_message(cid, role, text)
    return cid


def test_a_follow_up_reads_the_last_answer_and_offers_the_ml_agent(services):
    request = "descrivi l'idea compreso le sigle"
    cid = _chat(services, ("user", "Che idea vedi?"), ("assistant", ANSWER), ("user", request))
    context = on_demand.request_context(services, cid, request)
    assert "Graph Neural Network" in context
    candidates = domain_registry.candidates(services.settings, False, None)
    topics = detect_domains(f"{request}\n{context}", [])
    decision = asyncio.run(gather(services, candidates, request, [], domain_registry.reference_texts(),
                                  topics=topics, context=context))
    assert "mlresearch" in [offer.name for offer in decision.offered]


def test_a_message_with_its_own_topic_or_no_reference_reads_nothing_more(services):
    cid = _chat(services, ("user", "x"), ("assistant", ANSWER), ("user", "grazie mille"))
    assert on_demand.request_context(services, cid, "grazie mille") == ""
    assert on_demand.request_context(services, cid, "and what about the roman empire after that") == ""
    long = " ".join(["parola"] * 40) + " idea"
    assert on_demand.request_context(services, cid, long) == ""

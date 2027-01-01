"""
A short follow-up about something already in the chat reads the last answer for the agent offer (without it
short questions offered no agent, the topic being only in the pictures and in the previous answer, and the answer
invented what it did not know).
"""

from __future__ import annotations

import asyncio

from engine.domains.framework import on_demand
from engine.domains.framework import registry as domain_registry
from engine.domains.framework.agent_gate import gather
from engine.domains.framework.playbooks import detect_domains

ANSWER = ("Vediamo una pila di fotografie che diventa una griglia a sei celle, con la scritta CNN (probabilmente Convolutional "
          "Neural Network): un metodo tipico del machine learning con reti neurali su immagini.")


def _chat(services, *exchanges):
    cid = services.conversations.create_conversation(title="t")["id"]
    for role, text in exchanges:
        services.conversations.add_message(cid, role, text)
    return cid


def test_a_follow_up_reads_the_last_answer_and_offers_the_ml_agent(services):
    request = "spiega l'idea comprese le sigle"
    cid = _chat(services, ("user", "Che schema vedi?"), ("assistant", ANSWER), ("user", request))
    context = on_demand.request_context(services, cid, request)
    assert "Convolutional Neural Network" in context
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

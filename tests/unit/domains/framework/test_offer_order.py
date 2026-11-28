"""
offer_order (found live 2026-10-23): with the request's context (her previous answer), the agents the person's own
words support come first; the context-only ones follow by their trigger hits there (a topic word of her answer, e.g.
"bioinformatica" from a wrong FTIR link, no longer outranks "neural network" / "GNN").
"""

from __future__ import annotations

from types import SimpleNamespace

from engine.domains.framework import offer_order
from engine.domains.framework.on_demand import R_TOPIC, R_TRIGGER


def _offer(name, reason, strength=1):
    return SimpleNamespace(name=name, reason=reason, strength=strength, score=None)


def _candidate(name, triggers):
    return SimpleNamespace(name=name, kind="domain", triggers=tuple(triggers))


def test_context_only_offers_rank_by_their_hits_in_the_context(monkeypatch):
    from engine.domains.framework import on_demand

    candidates = [_candidate("bioinformatics", ["bioinformatics"]), _candidate("mlresearch", ["neural network", "deep learning"])]
    monkeypatch.setattr(on_demand, "trigger_hits",
                        lambda c, text: [t for t in c.triggers if t in text.lower()])
    monkeypatch.setattr(on_demand, "topic_candidates", lambda domains, cands: [])
    offers = [_offer("bioinformatics", R_TOPIC), _offer("mlresearch", R_TRIGGER)]
    context = "a graph neural network in deep learning; maybe bioinformatics"
    ranked = offer_order.ordered(offers, "spiegami lo schema, usa gli agenti", context, [], candidates)
    assert [o.name for o in ranked] == ["mlresearch", "bioinformatics"]
    # without context: the reason order, as before (a topic before a trigger)
    assert [o.name for o in offer_order.ordered(offers, "x", "", [], candidates)] == ["bioinformatics", "mlresearch"]

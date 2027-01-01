"""
Similarity offers of the Agent Gate (engine/domains/framework/on_demand.py SimilarityRule, agent.similarity_offers).

Found in the live smoke test once the GPU embeddings worked: "Repeat only the secret code word." offered presence,
music and writing, "Thanks. Which file did you read?" security, teacher and music, short follow-ups two or three
agents each, all by similarity alone. Measured with bge-m3: an everyday message sits at 0.50-0.60 against every agent,
so the fixed margin of 0.08 over the median offered an agent to three quarters of them.

  - cached embeddings (tests/fixtures/similarity_offers_bge-m3.json, scripts/dev/similarity_calibration.py): the
    cosines of real bge-m3 vectors for the routing corpus' near misses, positives and ~110 everyday messages, pushed
    through the gate's real matching code. The calibrated rule meets the targets, the legacy rule fails them;
  - the rule: margin in deviations of the other scores (leave-one-out, model-agnostic), short requests never
    offered by similarity, at most similarity_max_offers, the settings read with fallbacks, legacy = as before;
  - tiers: a similarity guess below similarity_directive_z is listed in the note but never named as THE agent to
    call (no directive line, no literal call, no harness fallback); a confident one still is;
  - ChatRunner, multi-turn: an explicit "use an agent" with a weak similarity guess gets the soft note and no
    delegation by CarlEgid; with a confident guess CarlEgid delegates; legacy keeps the directive.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.domains.framework import on_demand
from engine.domains.framework.on_demand import Candidate, Decision, Offer, SimilarityRule, turn_note
from scripts.dev import similarity_calibration as calibration

# The messages of the live smoke test that drew similarity offers (engine.log, 2026-10-12)
SMOKE = ["Read the attached text file: what is the secret code word?", "Repeat only the secret code word.",
         "Thanks. Which file did you read? Answer in one short sentence.", "Name another one.",
         "Thanks. Now name one warm color, in one sentence.", "Never mind. Just say hello in one short sentence.",
         "Thanks. In one sentence: what do the gears do?", "And of Italy? One sentence.",
         "Name a planet of the solar system, in one sentence.", "Summarise our conversation in one sentence."]


def _settings(**agent):
    return SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=[], **agent),
                           memory=SimpleNamespace(embedding_model=""))


def meets_targets(result: dict) -> bool:
    """
    Similarity alone almost never offers on everyday messages and near misses, and is right when it does; a
    confident (directive) guess is never wrong on an everyday message and at most 1% of the near misses (the corpus'
    near misses are field words on purpose: "how many calories are in an apple?" for cooking).
    """
    rates, counts = result["offer_rate"], result["counts"]
    wrong = [kind for kind, _, _ in result["wrong_confident"]]
    return (rates["everyday"] <= 0.03 and rates["near-miss"] <= 0.03 and result["precision"] >= 0.9
            and result["recall"] >= 0.4 and "everyday" not in wrong and "positive" not in wrong
            and wrong.count("near-miss") <= 0.01 * counts["near-miss"]["cases"])


@pytest.fixture(scope="module")
def fixture():
    return calibration.load("bge-m3")


# --------------------------------------------------------------------------- #
# Cached embeddings
# --------------------------------------------------------------------------- #

def test_fixture_covers_every_kind_and_the_smoke_messages(fixture):
    kinds = {row["kind"] for row in fixture["rows"]}
    assert kinds == {"positive", "near-miss", "everyday"}
    texts = {row["text"] for row in fixture["rows"]}
    assert set(SMOKE) <= texts
    assert all(len(row["scores"]) == len(fixture["agents"]) for row in fixture["rows"])


def test_calibrated_rule_meets_the_targets(fixture):
    result = calibration.evaluate(fixture, _settings(similarity_offers="calibrated"))
    assert meets_targets(result), result["offer_rate"] | {"recall": result["recall"], "precision": result["precision"]}


def test_legacy_rule_fails_the_targets(fixture):
    """The fixture catches the old thresholds: the fixed margin offers to most everyday messages."""
    result = calibration.evaluate(fixture, _settings(similarity_offers="legacy"))
    assert not meets_targets(result)
    assert result["offer_rate"]["everyday"] > 0.5 and result["precision"] < 0.3


def test_smoke_messages_get_no_similarity_offer(fixture):
    rows = [row for row in fixture["rows"] if row["text"] in SMOKE]
    calibrated, legacy = _settings(similarity_offers="calibrated"), _settings(similarity_offers="legacy")
    assert all(not calibration.offers(fixture, row, calibrated) for row in rows)
    assert sum(bool(calibration.offers(fixture, row, legacy)) for row in rows) >= len(rows) // 2


def test_a_stricter_setting_offers_less(fixture):
    loose = calibration.evaluate(fixture, _settings(similarity_offer_z=4.0))
    strict = calibration.evaluate(fixture, _settings(similarity_offer_z=7.0))
    assert strict["offers"] < loose["offers"] and strict["precision"] >= loose["precision"]


# --------------------------------------------------------------------------- #
# The rule
# --------------------------------------------------------------------------- #

def test_rule_reads_the_settings_with_fallbacks():
    assert SimilarityRule.of(None) == SimilarityRule()
    rule = SimilarityRule.of(_settings(similarity_offers="LEGACY", similarity_offer_z="x", similarity_min_words=3))
    assert rule.legacy and rule.z == on_demand.SIMILARITY_Z and rule.min_words == 3
    assert not SimilarityRule.of(_settings(similarity_offers="anything")).legacy


def test_margin_in_deviations_of_the_other_scores():
    rule = SimilarityRule()
    reference = [0.40, 0.41, 0.42, 0.40, 0.39, 0.41, 0.40, 0.42, 0.38, 0.75]
    background = rule.background(reference, 0.75)
    assert 0.75 not in background and len(background) == len(reference) - 1      # leave-one-out
    assert rule.bar(background) < 0.75 and rule.margin(background) == pytest.approx(
        max(on_demand.MARGIN, rule.z * on_demand.spread(background)))
    # the spread is robust: a second strong match does not hide the first one
    assert on_demand.spread(background + [0.74]) < 2 * on_demand.spread(background)
    # the same request on a scale twice as spread (another embedding model): the same decision
    wide = [0.2 + 2 * (s - 0.4) for s in reference]
    assert (wide[-1] >= rule.bar(rule.background(wide, wide[-1]))) == (0.75 >= rule.bar(background))
    # legacy: the fixed margin over the median of every score
    legacy = SimilarityRule(mode=on_demand.SIMILARITY_LEGACY)
    assert legacy.background(reference, 0.75) == reference
    assert legacy.bar(reference) == max(on_demand.MIN_SIMILARITY, 0.405 + on_demand.MARGIN)


def test_a_lone_candidate_without_references_is_never_offered():
    """Nothing to compare the score with: no offer, as with the legacy rule (its own score is the median)."""
    for mode in ("calibrated", "legacy"):
        rule = SimilarityRule(mode=mode)
        decision = Decision()
        assert on_demand.similarity_offers(rule, [Candidate("a", "x")], {"a": 1.0}, [1.0], decision) == []
        assert decision.unsure == []


def test_short_requests_are_never_offered_by_similarity():
    calls = []

    async def scores(services, text, candidates, reference_texts):
        calls.append(text)
        return {"astro": 0.9}, [0.4, 0.41, 0.39, 0.4, 0.42, 0.9]

    candidates = [Candidate("astro", "astronomy agent", "domain")]
    services = SimpleNamespace(settings=_settings())
    original = on_demand.similarity_scores
    on_demand.similarity_scores = scores
    try:
        short = asyncio.run(on_demand.decide(services, candidates, "the stars tonight?"))
        long = asyncio.run(on_demand.decide(services, candidates, "which stars and planets can I see tonight from here"))
        legacy = asyncio.run(on_demand.decide(SimpleNamespace(settings=_settings(similarity_offers="legacy")),
                                              candidates, "the stars tonight?"))
    finally:
        on_demand.similarity_scores = original
    assert short.offered == [] and calls[0] != "the stars tonight?"           # no embedding even computed
    assert [o.name for o in long.offered] == ["astro"] and long.offered[0].reason == "similarity"
    assert [o.name for o in legacy.offered] == ["astro"]


def test_at_most_max_offers_by_similarity_the_rest_unsure():
    rule = SimilarityRule(max_offers=1)
    reference = [0.40, 0.41, 0.39, 0.40, 0.42, 0.41, 0.40, 0.39, 0.90, 0.88]
    candidates = [Candidate("a", "x"), Candidate("b", "y")]
    decision = Decision()
    offers = on_demand.similarity_offers(rule, candidates, {"a": 0.88, "b": 0.90}, reference, decision)
    assert [o.name for o in offers] == ["b"] and [o.name for o in decision.unsure] == ["a"]


# --------------------------------------------------------------------------- #
# Tiers: a weak similarity guess is never THE agent to call
# --------------------------------------------------------------------------- #

def _similarity(name, confident):
    return Offer(name, "domain", on_demand.R_SIMILARITY, "0.60 vs 0.55", 0.6, summary=f"{name} things",
                 confident=confident)


def test_weak_similarity_guess_gets_no_directive_and_no_literal_call():
    weak = Decision([_similarity("music", False)])
    note = turn_note(weak, directive=True, explicit=True)
    assert "- music: music things" in note
    assert "do not answer yourself first" not in note and "Call: delegate_task" not in note
    assert on_demand.directive_targets(weak, explicit=True) == []
    sure = Decision([_similarity("music", True)])
    note = turn_note(sure, directive=True, explicit=True)
    assert 'call delegate_task with agent="music"' in note and 'Call: delegate_task({"agent": "music"' in note
    # a deterministic offer is always confident (the default): unchanged
    trigger = Decision([Offer("music", "domain", on_demand.R_TRIGGER, "karaoke", summary="music things")])
    assert 'Call: delegate_task({"agent": "music"' in turn_note(trigger, directive=True)


def test_harness_top_offer_needs_a_confident_guess():
    from engine.domains.framework.agent_gate import GateRecord, top_offer_confident

    def loop(record):
        return SimpleNamespace(gate_record=record)
    assert top_offer_confident(loop(GateRecord(candidates=[_similarity("music", False)]))) is False
    assert top_offer_confident(loop(GateRecord(candidates=[_similarity("music", True)]))) is True
    assert top_offer_confident(loop(GateRecord())) is True


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

ASK = "use an agent for this please, I want it done properly by a specialist"


BACKGROUND = [0.45, 0.46, 0.44, 0.45, 0.47, 0.46, 0.45, 0.44, 0.46]


def _scores(math):
    async def scores(services, text, candidates, reference_texts):
        own = {c.name: (math if c.name == "mathematics" else 0.45) for c in candidates}
        return own, BACKGROUND + list(own.values())
    return scores


def _weak_score() -> float:
    """Between the bar (similarity_offer_z) and the directive (similarity_directive_z) of the chat's background."""
    rule = SimilarityRule()
    background = BACKGROUND + [0.45, 0.45]                       # the reference texts and the two other agents
    centre, unit = __import__("statistics").median(background), on_demand.spread(background)
    return centre + unit * (rule.z + rule.directive_z) / 2


def test_chat_weak_guess_soft_note_confident_guess_delegates(services, tmp_path, monkeypatch):
    from tests.unit.agents.loop.test_loop_agent_claim import PLAIN, _turn, answer
    from tests.unit.agents.loop.test_loop_harness_delegation import FROM_RESULT, _chat, _spy
    from tests.unit.domains.framework.test_framework_on_demand import _requests

    runner, fake, seen, chat = _chat(services, tmp_path, monkeypatch)
    ran = _spy(monkeypatch)
    weak = _weak_score()
    assert weak > on_demand.MIN_SIMILARITY
    monkeypatch.setattr(on_demand, "similarity_scores", _scores(weak))
    start = len(seen)
    _turn(runner, fake, chat, ASK, [answer(PLAIN)], language="en")
    note = [m for m in _requests(seen, start)[0]["messages"] if m["role"] == "user" and ASK in str(m["content"])][-1]
    assert "- mathematics:" in note["content"]
    assert "do not answer yourself first" not in note["content"] and "Call: delegate_task" not in note["content"]
    assert ran == []                                                  # CarlEgid did not start a weak guess

    monkeypatch.setattr(on_demand, "similarity_scores", _scores(0.90))
    start = len(seen)
    _turn(runner, fake, chat, ASK, [answer(PLAIN), answer(FROM_RESULT)], language="en")
    note = [m for m in _requests(seen, start)[0]["messages"] if m["role"] == "user" and ASK in str(m["content"])][-1]
    assert 'call delegate_task with agent="mathematics"' in note["content"]
    assert [agent for agent, _ in ran] == ["mathematics"]

    services.settings.agent.similarity_offers = "legacy"             # legacy: the weak guess is directive, as before
    monkeypatch.setattr(on_demand, "similarity_scores", _scores(weak))
    start = len(seen)
    _turn(runner, fake, chat, ASK, [answer(PLAIN), answer(FROM_RESULT)], language="en")
    note = [m for m in _requests(seen, start)[0]["messages"] if m["role"] == "user" and ASK in str(m["content"])][-1]
    assert 'call delegate_task with agent="mathematics"' in note["content"]

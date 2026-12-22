"""
The NLI stage of the document check (TODO RAG-NLI, engine/knowledge/claim_nli.py, knowledge.claim_nli OFF): each
sentence the lexical and number checks passed is read with its closest excerpt sentences; a contradicted one is
flagged too. It only adds evidence: a flag of the other checks stays, a sentence they flagged is not even asked.
Offline, with a tiny fake scorer (the real model: test_claim_nli_worker.py).
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.knowledge import claim_nli, claim_support
from engine.knowledge.grounding import Excerpt, check_grounding

EXCERPTS = [Excerpt(1, "notes.md", "Supplier invoices — accounting notes, year 2025.\n"
                                   "Every invoice above 1,000 EUR needs the approval of the finance manager, Giulia "
                                   "Martini, before payment.\n"
                                   "Invoice INV-2025-0187 from Nordic Paper AB: 3,450.00 EUR for printing paper.")]
TRUE = "Supplier invoices above 1,000 euros need the approval of the finance manager, Giulia Martini."
SWAPPED = "Supplier invoices above 1,000 euros need the approval of the finance manager, Nordic Paper."
WRONG_NUMBER = "Invoice INV-2025-0187 from Nordic Paper was 3,950.00 euros for printing paper."
ENTAILED, CONTRADICTED = [0.95, 0.04, 0.01], [0.01, 0.04, 0.95]


class FakeScorer:
    """Contradiction when the claim names Nordic Paper as the approver, entailment otherwise; records the pairs."""

    def __init__(self, everything_entailed: bool = False):
        self.pairs: list[tuple[str, str]] = []
        self.everything_entailed = everything_entailed

    def score(self, pairs):
        self.pairs += pairs
        return [ENTAILED if self.everything_entailed or "approval of the finance manager, Nordic" not in hypothesis
                else CONTRADICTED for _, hypothesis in pairs]


def check(answer: str, nli=None):
    return asyncio.run(check_grounding(answer, EXCERPTS, nli=nli))


def test_a_swapped_name_the_other_checks_pass_is_flagged_by_the_nli_stage():
    assert check(f"{TRUE} {SWAPPED}").unsupported == []                     # today: both pass
    scorer = FakeScorer()
    report = check(f"{TRUE} {SWAPPED}", scorer)
    assert report.unsupported == [SWAPPED] and report.nli_verdicts == {SWAPPED: claim_nli.CONTRADICTED}
    assert report.nli.startswith("on: 2 claims")
    premises = {premise for premise, hypothesis in scorer.pairs if hypothesis.strip() == SWAPPED}
    assert any("Giulia" in premise for premise in premises)                 # read against the closest excerpt sentence


def test_the_stage_never_removes_a_flag_and_never_reads_a_flagged_sentence():
    answer = f"{TRUE} {WRONG_NUMBER}"
    before = check(answer).unsupported
    assert before == [WRONG_NUMBER]
    scorer = FakeScorer(everything_entailed=True)
    assert check(answer, scorer).unsupported == before
    assert all(WRONG_NUMBER not in hypothesis for _, hypothesis in scorer.pairs)


def test_off_or_skipped_the_check_is_exactly_as_before():
    class Unavailable:
        def score(self, pairs):
            raise claim_nli.NliUnavailable("the NLI worker has exited")

    answer = f"{TRUE} {SWAPPED} {WRONG_NUMBER}"
    off = check(answer)
    skipped = check(answer, Unavailable())
    assert skipped.unsupported == off.unsupported and off.nli == "" and skipped.nli.startswith("skipped:")


def test_the_closest_excerpt_sentences_come_first_and_the_pairs_are_capped(monkeypatch):
    views, _ = claim_support.views_of([EXCERPTS[0].text])
    closest = claim_support.closest_sentences(SWAPPED, views, 2)
    assert len(closest) == 2 and closest[0].startswith("Every invoice above") and "Giulia Martini" in closest[0]
    assert claim_support.closest_sentences("Lorem ipsum dolor sit amet.", views, 2) == []
    monkeypatch.setattr(claim_nli, "MAX_PAIRS", 3)
    pairs, owners = claim_nli.pairs_of([(0, SWAPPED), (1, TRUE + " " * 10 + "x" * 900)], views)
    assert len(pairs) == 2 and {index for index, _ in owners} == {0}          # the second claim no longer fits
    assert all(len(hypothesis) <= claim_nli.CLAIM_CHARS and len(premise) <= claim_nli.PREMISE_CHARS
               for premise, hypothesis in pairs)


def test_the_verdict_rule():
    assert claim_nli.judge([], ENTAILED) is None
    assert claim_nli.judge([ENTAILED, ENTAILED], ENTAILED) is None
    neutral = [0.05, 0.9, 0.05]
    assert claim_nli.judge([CONTRADICTED], neutral) == claim_nli.CONTRADICTED              # the closest says otherwise
    assert claim_nli.judge([ENTAILED, CONTRADICTED], neutral) == claim_nli.CONTRADICTED    # one of two tied closest
    assert claim_nli.judge([ENTAILED, CONTRADICTED], ENTAILED) is None      # the passage entails it: another fact
    assert claim_nli.judge([[0.3, 0.2, 0.5]], [0.3, 0.4, 0.3]) is None      # contradiction too weak
    assert claim_nli.judge([[0.0, 0.35, 0.65]], [0.5, 0.4, 0.1]) is None    # no margin over the passage's entailment
    assert claim_nli.judge([[0.0, 1.0, 0.0]], [0.0, 1.0, 0.0]) is None      # neutral: ENTAILMENT_MIN 0, no verdict


def test_two_pairs_a_claim_the_closest_sentence_alone_then_the_passage():
    views, _ = claim_support.views_of([EXCERPTS[0].text])
    pairs, owners = claim_nli.pairs_of([(4, SWAPPED)], views)
    assert owners == [(4, False), (4, True)]
    first, passage = (premise for premise, _ in pairs)
    second = claim_support.closest_sentences(SWAPPED, views, 2)[1]
    assert first.startswith("Every invoice above") and first in passage and second in passage
    assert "accounting notes" in passage                                    # a neighbour of the closest sentence
    window = claim_support.closest_sentences(SWAPPED, views, 1, context=1)[0]
    assert window.startswith("Supplier invoices") and window.endswith("printing paper.")    # one sentence each side


def test_only_the_closest_sentence_is_read_alone_or_every_one_tied_with_it():
    """A less close sentence is a neighbouring fact (never read alone); equally close ones are all read."""
    views, _ = claim_support.views_of([EXCERPTS[0].text])
    assert claim_support.closest_sentences(SWAPPED, views, 3, ties_only=True) == \
        claim_support.closest_sentences(SWAPPED, views, 1)                  # one closest: the second is not read
    pairs, owners = claim_nli.pairs_of([(4, SWAPPED)], views)
    assert owners == [(4, False), (4, True)]
    tied = [Excerpt(1, "a.md", "The monthly rent is 920 euros.\nFrom July the monthly rent is 950 euros.\n"
                               "The deposit is 2,760 euros.")]
    views, _ = claim_support.views_of([tied[0].text])
    claim = "The monthly rent is 980 euros."                                # its number in neither: a tie
    alone = claim_support.closest_sentences(claim, views, 3, ties_only=True)
    assert alone == ["The monthly rent is 920 euros.", "From July the monthly rent is 950 euros."]
    pairs, owners = claim_nli.pairs_of([(0, claim)], views)
    assert owners == [(0, False), (0, False), (0, True)]                    # both tied sentences, then the passage
    assert [premise for premise, _ in pairs[:2]] == alone


def test_the_document_check_asks_the_stage_only_when_its_switch_is_on(monkeypatch):
    from engine.knowledge import grounding

    asked = []
    monkeypatch.setattr(claim_nli, "worker_for", lambda settings: asked.append(settings) or (None, "unused"))
    knowledge = SimpleNamespace(grounding_check=True, grounding_regenerate=False, claim_nli=False)
    settings = SimpleNamespace(knowledge=knowledge, memory=SimpleNamespace(embedding_model="e"))
    services = SimpleNamespace(settings=settings, ollama=SimpleNamespace(embed=None))
    loop = SimpleNamespace(tool_log=[("search_documents", True)], tool_outputs=[
        "[1] notes.md — relevance 0.90\n" + EXCERPTS[0].text], closed_by_system=False)

    async def emit(event):
        pass

    async def embed(model, texts):
        raise RuntimeError("no embeddings here")

    services.ollama.embed = embed
    report = asyncio.run(grounding.check_document_answer(services, loop, "", f"{TRUE} {SWAPPED}", "m", emit))
    assert report.unsupported == [] and report.nli == "" and asked == []
    knowledge.claim_nli = True
    monkeypatch.setattr(claim_nli, "worker_for", lambda settings: (None, "the NLI model is not on this computer"))
    report = asyncio.run(grounding.check_document_answer(services, loop, "", f"{TRUE} {SWAPPED}", "m", emit))
    assert report.unsupported == [] and report.nli == "skipped: the NLI model is not on this computer"
    monkeypatch.setattr(claim_nli, "worker_for", lambda settings: (FakeScorer(), ""))
    report = asyncio.run(grounding.check_document_answer(services, loop, "", f"{TRUE} {SWAPPED}", "m", emit))
    assert report.unsupported == [SWAPPED] and report.nli.startswith("on:")


def test_two_chat_turns_with_the_stage_on_carry_its_verdicts_in_the_evidence_card(services, monkeypatch, tmp_path):
    """Through the real ChatRunner: the swapped name is flagged in the note and the card, and a second turn works."""
    from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
    from tests.unit.knowledge.test_document_rag import MODEL, ScriptedModel, call_chunk, drain, text_chunk
    from tests.unit.knowledge.test_document_trust import document_services

    swapped = "The monthly rent of the flat is 850 euros, paid to Nordic Paper."
    recorder = ScriptedModel([
        call_chunk("search_documents", {"query": "monthly rent of the lease"}),
        text_chunk(f"{swapped} It is due on the 5th of each month [1]."),
        call_chunk("search_documents", {"query": "rent due date"}),
        text_chunk("The monthly rent is 850 euros, due on the 5th [1]."),
    ])
    document_services(services, monkeypatch, tmp_path, recorder)

    class Scorer:
        def score(self, pairs):
            return [CONTRADICTED if "Nordic" in hypothesis else ENTAILED for _, hypothesis in pairs]

    monkeypatch.setattr(claim_nli, "worker_for", lambda settings: (Scorer(), ""))
    services.settings.knowledge.claim_nli = True
    runner = ChatRunner(services)
    first = asyncio.run(drain(runner.stream_turn(ChatTurnRequest(conversation_id=None, message="What is my rent?",
                                                                 model=MODEL, language="en"))))
    cid = first[0]["conversation"]["id"]
    second = asyncio.run(drain(runner.stream_turn(ChatTurnRequest(conversation_id=cid, message="When is it due?",
                                                                  model=MODEL, language="en"))))
    assert first[-1]["type"] == "done" and second[-1]["type"] == "done"
    messages = services.conversations.list_messages(cid)
    notes = [m["content"] for m in messages
             if m["role"] == "assistant" and m["content"].startswith("> **Document check**")]
    assert len(notes) == 1 and "Nordic Paper" in notes[0]
    cards = [a for m in messages for a in (m.get("attachments") or []) if a.get("kind") == "evidence"]
    assert len(cards) == 2 and cards[0]["grounding"]["nli_verdicts"] == {swapped: claim_nli.CONTRADICTED}
    assert cards[1]["grounding"]["unsupported"] == [] and cards[1]["grounding"]["nli"].startswith("on:")


def test_the_development_and_held_out_splits_partition_the_frozen_set():
    """scripts/eval/grounding_perturbations.py: frozen on dev (odd questions), reported on held-out (even ones)."""
    import json

    from scripts.eval import grounding_perturbations as measure

    perturbations = json.loads(measure.OUT.read_text("utf-8"))
    dev, held = (asyncio.run(measure.measure(perturbations, split)) for split in ("dev", "held-out"))
    assert (dev["true_sentences"], held["true_sentences"]) == (17, 20)
    assert dev["perturbations"] + held["perturbations"] == 114
    assert {kind: dev["per_kind"][kind]["items"] for kind in measure.KINDS}["entity_swap"] == 8
    assert measure.in_split("q13", "dev") and measure.in_split("q12", "held-out") and measure.in_split("q12", "all")

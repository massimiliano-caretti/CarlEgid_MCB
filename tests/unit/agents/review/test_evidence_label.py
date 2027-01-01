"""
EV-3 (EV26-03), evidence labels on answers (engine/agents/review/evidence_label.py): one label per answer from the
checks that already ran in the turn, no model call and no probability. Supported, ambiguous and unanswerable document
fixtures get supported / partly supported / not answerable, a coding turn's verification card and the receipts map to
verified / partly / not checked, the weakest verdict wins, and a plain chat gets NO label. Through the real ChatRunner
(the document-QA harness of tests/unit/knowledge/test_document_rag.py, a scripted model): the label is stored with the
answer's turn statistics only with agent.evidence_labels on, a later plain turn gets none; the footer shows it.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.agents.review import evidence_label as ev
from engine.knowledge.evidence import KIND_AUTOMATIC, KIND_TOOL, SearchRecord
from engine.knowledge.grounding import GroundingReport
from tests.unit.knowledge.test_document_rag import (MODEL, ScriptedModel, call_chunk, drain, offline, run, text_chunk,
                                                   write)

PROJECT_ROOT = Path(__file__).resolve().parents[4]
HIT = {"n": 1, "path": "/fake/lease.txt", "excerpt": "the monthly rent is 850 euros"}


def _search(kind: str = KIND_TOOL, hits: int = 1) -> SearchRecord:
    return SearchRecord(kind, "monthly rent", hits=[dict(HIT) for _ in range(hits)])


# --------------------------------------------------------------------------- #
# The label from the checks of a turn (fixtures)
# --------------------------------------------------------------------------- #

def test_supported_ambiguous_and_unanswerable_document_fixtures():
    supported = ev.turn_label(GroundingReport(checked=3, unsupported=[]), [_search()])
    assert supported == {"label": "supported", "checks": [
        {"check": "grounding", "verdict": "supported", "checked": 3, "unsupported": 0}]}
    ambiguous = ev.turn_label(GroundingReport(checked=3, unsupported=["The deposit is 3000 euros."]), [_search()])
    assert ambiguous["label"] == "partly_supported"
    nothing_found = ev.turn_label(None, [_search(hits=0)])                     # the search retrieved nothing
    assert nothing_found["label"] == "not_answerable" and nothing_found["checks"][0]["excerpts"] == 0
    only_mode = ev.turn_label(GroundingReport(), [], documents_only=True)       # documents only, no excerpt at all
    assert only_mode["label"] == "not_answerable"
    backed_by_none = ev.turn_label(GroundingReport(checked=2, unsupported=["a", "b"]), [_search()])
    assert backed_by_none["label"] == "not_answerable"                         # excerpts found, none backs the answer
    unchecked = ev.turn_label(None, [_search()])                               # searched, grounding switched off
    assert unchecked["label"] == "not_checked"
    assert not any(isinstance(value, float) for row in ambiguous["checks"] for value in row.values())   # no probability


def test_a_plain_chat_gets_no_label():
    assert ev.turn_label() is None
    assert ev.turn_label(None, [_search(KIND_AUTOMATIC)]) is None              # excerpts in the context, not used
    assert ev.turn_label(GroundingReport(checked=0), [_search()]) is None      # nothing to check in the answer
    assert ev.turn_label(review=SimpleNamespace(card=None, claims=None)) is None   # a coding question, no card
    assert ev.turn_label(receipts={}) is None


def test_coding_card_and_receipts_and_the_weakest_verdict():
    def review(status):
        return SimpleNamespace(card={"status": status}, claims=SimpleNamespace(claims=["c"], corrections=[]))

    assert ev.turn_label(review=review("ok"))["label"] == "verified"
    assert ev.turn_label(review=review("partial"))["label"] == "partly_supported"
    assert ev.turn_label(review=review("issues"))["label"] == "partly_supported"
    assert ev.turn_label(review=review("unverified"))["label"] == "not_checked"
    assert ev.turn_label(review=review("ok"))["checks"][0] == {"check": "verification", "verdict": "verified",
                                                               "status": "ok", "claims": 1, "claims_corrected": 0}
    assert ev.turn_label(receipts={"passed": 2, "failed": 0, "unknown": 0})["label"] == "verified"
    assert ev.turn_label(receipts={"passed": 2, "failed": 1, "unknown": 0})["label"] == "partly_supported"
    assert ev.turn_label(receipts={"passed": 0, "failed": 0, "unknown": 1})["label"] == "not_checked"
    mixed = ev.turn_label(GroundingReport(checked=2, unsupported=[]), [_search()], receipts={"passed": 1})
    assert mixed["label"] == "supported" and [c["check"] for c in mixed["checks"]] == ["grounding", "receipts"]
    weakest = ev.turn_label(review=review("ok"), receipts={"passed": 1, "unknown": 1})
    assert weakest["label"] == "not_checked"
    assert ev.turn_label(None, [_search(hits=0)], review=review("ok"))["label"] == "not_answerable"


def test_receipt_counts_are_kept_per_turn():
    from engine.agents.loop import receipt_check

    loop = SimpleNamespace()
    assert receipt_check.counts(loop) == {}
    loop.__dict__["_receipt_counts"] = {"passed": 1, "failed": 0, "unknown": 0}
    assert receipt_check.counts(loop) == {"passed": 1, "failed": 0, "unknown": 0}


# --------------------------------------------------------------------------- #
# Through the real ChatRunner: stored with the answer, only when on, none on a plain turn
# --------------------------------------------------------------------------- #

def test_labels_are_stored_with_each_checked_answer_and_a_plain_turn_gets_none(services, monkeypatch, tmp_path):
    from engine.agents.chat.runner import ChatRunner, ChatTurnRequest

    knowledge = services.knowledge
    knowledge.options.reranker = "off"
    write(tmp_path / "home", "lease.txt", "Lease of the flat: the monthly rent is 850 euros, due on the 5th.")
    source = knowledge.add_source(str(tmp_path / "home"), None)
    ambiguous = "The monthly rent is 850 euros, due on the 5th [1]. The deposit is 3000 euros."
    recorder = ScriptedModel([
        call_chunk("search_documents", {"query": "monthly rent of the lease"}), text_chunk(ambiguous),
        call_chunk("search_documents", {"query": "monthly rent of the lease"}), text_chunk(ambiguous),
        call_chunk("search_documents", {"query": "monthly rent of the lease"}),
        text_chunk("The monthly rent of the flat is 850 euros [1]."),
        call_chunk("search_documents", {"query": "parking space"}),
        text_chunk("I did not find anything about a parking space in your documents."),
    ])
    offline(services, monkeypatch, recorder)
    run(knowledge.index_source(source["id"]))
    searching = knowledge.search

    async def search(query, *args, **kwargs):                  # the parking question retrieves nothing relevant
        return [] if "parking" in query else await searching(query, *args, **kwargs)

    monkeypatch.setattr(knowledge, "search", search)
    runner = ChatRunner(services)

    async def scenario():
        cid, events = None, []
        for index, text in enumerate(("What is the monthly rent?", "The rent, please?", "And the rent again?",
                                      "Is there a parking space?", "Thanks!")):
            services.settings.agent.evidence_labels = index > 0           # the first turn with the switch off
            request = ChatTurnRequest(conversation_id=cid, message=text, model=MODEL, language="en")
            events.append(await drain(runner.stream_turn(request)))
            cid = cid or events[0][0]["conversation"]["id"]
        return cid, events

    cid, events = run(scenario())
    assert all(turn[-1]["type"] == "done" and not [e for e in turn if e["type"] == "error"] for turn in events)
    answers = [m for m in services.conversations.list_messages(cid)
               if m["role"] == "assistant" and (m.get("stats") or {}).get("turn")]
    labels = [(m["stats"]["turn"].get("evidence") or {}).get("label") for m in answers]
    assert labels == [None, "partly_supported", "supported", "not_answerable", None]
    assert answers[1]["content"].startswith("> **Document check**")      # the footer of the turn's last message
    assert answers[1]["stats"]["turn"]["evidence"]["checks"] == [
        {"check": "grounding", "verdict": "partly_supported", "checked": 2, "unsupported": 1}]


@pytest.mark.skipif(shutil.which("node") is None, reason="node not available")
def test_the_footer_shows_the_label_and_nothing_without_one():
    module = (PROJECT_ROOT / "interface" / "js" / "components" / "activity_line.js").as_uri()
    script = f"""
import {{ turnFooter }} from "{module}";
const base = {{ elapsed_s: 34, output_tokens: 2100, tokens_per_s: 12.3 }};
console.log(JSON.stringify([turnFooter({{ ...base, evidence: {{ label: "supported" }} }}),
  turnFooter({{ ...base, evidence: {{ label: "not_answerable" }} }}), turnFooter(base),
  turnFooter({{ ...base, evidence: {{ label: "made-up" }} }})]));
"""
    result = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == ["34 s · 2.1k tokens · 12 t/s · Supported by sources",
                                         "34 s · 2.1k tokens · 12 t/s · Not answerable from the sources",
                                         "34 s · 2.1k tokens · 12 t/s", "34 s · 2.1k tokens · 12 t/s"]

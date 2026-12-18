"""
EV-5 (EV26-09): conflicting values among the retrieved excerpts (engine/knowledge/value_conflicts.py,
knowledge.value_conflicts).

  - the labelled fixtures (eval/value_conflicts/cases.jsonl): conflicting, unit-equivalent, different-period,
    different-date, unclear-period and trap cases told apart; the false conflicts are counted (and must be 0)
  - units, rounding and ambiguous separators by code
  - the turn note's excerpts and the search_documents tool: both values named with their sources after the excerpts,
    unresolved; the evidence card records them; the switch off: the excerpts byte-identical to before
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from engine.agents.chat.turn_context import documents_section
from engine.knowledge import value_conflicts as vc
from engine.knowledge.evidence import EvidenceRegistry, evidence_card, record_search
from engine.knowledge.index_model import SearchHit

ROOT = Path(__file__).resolve().parents[3]
CASES = ROOT / "eval" / "value_conflicts" / "cases.jsonl"


def _cases() -> list[dict]:
    return [json.loads(line) for line in CASES.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_the_fixtures_are_told_apart_and_false_conflicts_counted():
    cases = _cases()
    kinds = {case["expected"] for case in cases}
    assert {"conflict", "equivalent", "different_period", "different_date", "period_unclear", "none"} <= kinds
    result = vc.measure(cases)
    assert result["wrong"] == [], result["wrong"]
    assert result["false_conflicts"] == 0 and result["missed_conflicts"] == 0
    assert result["conflicts_found"] == result["conflicts_expected"] == sum(c["expected"] == "conflict" for c in cases)
    assert result["cases"] == result["right"] == len(cases)


def test_a_false_conflict_is_counted():
    trap = {"id": "x", "expected": "equivalent", "excerpts": [
        {"source": "a", "text": "The bridge length is 1.5 km."}, {"source": "b", "text": "The bridge length is 1.9 km."}]}
    result = vc.measure([trap])
    assert result["false_conflicts"] == 1 and result["wrong"] == [{"id": "x", "expected": "equivalent",
                                                                   "found": "conflict"}]


@pytest.mark.parametrize("first,second,outcome", [
    ("Net weight: 2.5 kg.", "Net weight: 2500 g.", "equivalent"),
    ("Net weight: 2.5 kg.", "Net weight: 2,500 g.", "equivalent"),          # thousands, or two and a half grams
    ("Net weight: 1.500 kg.", "Net weight: 1500 kg.", "equivalent"),        # an ambiguous separator: both readings
    ("Revenue in 2023 was €12 million.", "Revenue in 2023 was €12,480,000.", "equivalent"),   # rounding of 12
    ("Revenue in 2023 was €12.0 million.", "Revenue in 2023 was €12,480,000.", "conflict"),   # 12.0: not rounding
    ("Average temperature: 20 °C", "Average temperature: 293.15 K", "equivalent"),
    ("Revenue in 2023 was €12.5 million.", "Revenue in Q3 2023 was €3.1 million.", "different_period"),
])
def test_pairs(first, second, outcome):
    a, b = vc.facts(first, 1, "a"), vc.facts(second, 2, "b")
    assert len(a) == 1 and len(b) == 1, (a, b)
    assert vc.compare(a[0], b[0]) == outcome


def test_no_value_without_a_unit_a_subject_or_outside_its_sentence():
    assert vc.facts("Room 214 is on floor 2. See page 12 of the 2023 edition.") == []
    assert vc.facts("€12 million.") == []                                     # no subject: no fact
    found = vc.facts("Revenue was €12.5 million in 2023, while costs were €9 million.")
    assert [(f.subject_text, f.raw) for f in found] == [("Revenue", "€12.5 million"), ("costs", "€9 million")]


def _hits() -> list[SearchHit]:
    return [SearchHit(text="Annual report. Revenue in 2023 was €12.5 million.", path="/docs/report_a.pdf",
                      location="page 2", score=0.8),
            SearchHit(text="Board summary. In 2023 the revenue reached 13.1 million EUR.", path="/docs/board.pdf",
                      location="page 1", score=0.7),
            SearchHit(text="Revenue in 2022 was €11 million.", path="/docs/report_2022.pdf", location="page 3",
                      score=0.6)]


def test_the_turn_note_names_both_values_with_their_sources_only_with_the_switch():
    off = documents_section(_hits())
    on = documents_section(_hits(), conflicts=True)
    assert "Conflicting values" not in off
    assert on.startswith(off)
    added = on[len(off):]
    assert added == ("\nConflicting values in these excerpts (not resolved: give both with their sources, unless a "
                     "source says which one holds):\n- Revenue (2023): [1] report_a.pdf says €12.5 million; "
                     "[2] board.pdf says 13.1 million EUR")
    assert documents_section(_hits()[:1], conflicts=True) == documents_section(_hits()[:1])    # one excerpt: as before
    no_conflict = [_hits()[0], _hits()[2]]                                    # 2023 and 2022: two periods
    assert documents_section(no_conflict, conflicts=True) == documents_section(no_conflict)


def test_the_evidence_card_records_them_only_with_the_switch():
    registry = EvidenceRegistry()
    record_search(registry, "c", "tool", "revenue 2023", [], _hits(), None)
    assert evidence_card(registry.take("c"))["conflicts"] == []
    record_search(registry, "c", "tool", "revenue 2023", [], _hits(), None, conflicts=True)
    assert evidence_card(registry.take("c"))["conflicts"] == [{
        "subject": "Revenue", "period": "2023", "first": {"n": 1, "name": "report_a.pdf", "value": "€12.5 million"},
        "second": {"n": 2, "name": "board.pdf", "value": "13.1 million EUR"}}]


def test_the_search_tool_adds_the_note_only_with_the_switch(services, tmp_path, monkeypatch):
    from engine.tools.personal.knowledge import SearchDocumentsTool
    from tests.unit.knowledge.test_document_quality import tool_context
    from tests.unit.knowledge.test_document_rag import FakeClient, write

    services.knowledge._client = FakeClient()
    monkeypatch.setattr(services.settings.knowledge, "neighbour_chunks", 0)
    monkeypatch.setattr(services.settings.knowledge, "query_decomposition", "off")
    write(tmp_path / "docs", "report_a.txt", "Annual report of the cooperative. Revenue in 2023 was €12.5 million.")
    write(tmp_path / "docs", "board.txt", "Board summary of the cooperative. In 2023 the revenue reached 13.1 million EUR.")
    asyncio.run(services.knowledge.index_source(services.knowledge.add_source(str(tmp_path / "docs"), None)["id"]))
    context = tool_context(services)
    tool = SearchDocumentsTool()
    before = asyncio.run(tool.run({"query": "cooperative revenue 2023", "max_results": 5}, context)).output
    assert "report_a.txt" in before and "board.txt" in before and "Conflicting values" not in before
    monkeypatch.setattr(services.settings.knowledge, "value_conflicts", True)
    after = asyncio.run(tool.run({"query": "cooperative revenue 2023", "max_results": 5}, context)).output
    assert after.startswith(before.rstrip())
    assert "Conflicting values in these excerpts" in after and "€12.5 million" in after and "13.1 million EUR" in after
    assert "report_a.txt says" in after and "board.txt says" in after

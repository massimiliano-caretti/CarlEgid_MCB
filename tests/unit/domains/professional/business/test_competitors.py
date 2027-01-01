"""
Competitor tables of the "business" agent (engine/domains/professional/business/competitors.py and the tool
business_competitors in competitor_tool.py). Integrates the untracked competitive_analysis draft (audit
2026-10-14 #18) keeping its acceptance intent:

  - normal case: CarlEgid compared with LangChain, AutoGen and CrewAI, a "Feature Comparison Table" section;
  - edge cases: no data for a competitor is said ("not found", coverage 0), a cell without a source is left out;
  - negative cases: invalid input raises BusinessError with a clear message (the tool returns a failure);
  - honesty ("no unverified facts"): every value in the table has a numbered source, CarlEgid's own facts are
    computed from its code at run time, nothing is rated or ranked, no claim about a competitor is ever written
    by the code;
  - the tool: registered on the business agent, writes .md + .csv in the outputs folder under free names.
"""

from __future__ import annotations

import asyncio
import csv
import re

import pytest

from engine.domains.professional.business import BusinessError
from engine.domains.professional.business.competitors import (
    DEFAULT_FRAMEWORKS, DOMAIN_FEATURE, LOOP_FEATURE, NOT_FOUND, build_table, competitive_table,
    carlegid_facts, generate_competitive_report, render_markdown,
)
from tests.unit.domains.professional.business.test_business_agent import _context

LINK = "https://example.org/pricing"


def _table_section(report: str) -> str:
    match = re.search(r"###.*?Feature Comparison Table.*?\n(.*?)\n###", report, re.DOTALL)
    assert match is not None, "the report must contain a feature comparison table"
    return match.group(1)


def test_default_report_compares_carlegid_with_three_frameworks():
    report = generate_competitive_report()
    assert set(DEFAULT_FRAMEWORKS) == {"LangChain", "AutoGen", "CrewAI"}
    header = _table_section(report).strip().splitlines()[0]
    assert header == "| Feature | CarlEgid | LangChain | AutoGen | CrewAI |"
    assert "compared with LangChain, AutoGen, CrewAI" in report


def test_carlegid_facts_are_computed_from_the_code():
    from engine.agents.loop.agent_loop import AgentLoop
    from engine.domains.framework.registry import BUILTIN_MODULES

    facts = {fact["feature"]: fact for fact in carlegid_facts()}
    assert f"composed of {len(AgentLoop.__bases__)} mixins" in facts[LOOP_FEATURE]["value"]
    assert all(base.__name__ in facts[LOOP_FEATURE]["value"] for base in AgentLoop.__bases__)
    assert facts[DOMAIN_FEATURE]["value"].startswith(f"{len(BUILTIN_MODULES)} built-in")
    assert all(fact["source"].startswith("engine/") for fact in facts.values())


def test_no_unverified_facts_in_the_default_report():
    report = generate_competitive_report()
    rows = [line for line in _table_section(report).splitlines() if line.startswith("|")][2:]
    sources = re.findall(r"^(\d+)\. (.+)$", report.split("### Sources", 1)[1], re.MULTILINE)
    assert len(sources) == 2
    assert len(rows) == 2
    for row in rows:
        cells = [c.strip() for c in row.strip("|").split("|")][1:]
        assert re.search(r"\[\d+\]$", cells[0])                    # CarlEgid: computed, with its source
        assert cells[1:] == [NOT_FOUND] * 3                          # nothing is said about the competitors
    assert "No sourced data for LangChain, AutoGen, CrewAI" in report
    assert not re.search(r"★|☆|\b\d+/10\b|\bbest\b|\bsuperior\b|\bleader\b", report, re.IGNORECASE)


def test_sourced_cells_unsourced_claims_and_missing_cells():
    table = build_table("Bakery Rossi", ["Forno Bianchi", "Pane & Co"], ["price per kg", "delivery"], [
        {"entity": "forno bianchi", "feature": "Price per kg", "value": "4.20 EUR", "source": LINK},
        {"entity": "Bakery Rossi", "feature": "delivery", "value": "yes | same day", "source": "listino.pdf"},
        {"entity": "Pane & Co", "feature": "delivery", "value": "free delivery", "source": ""},
    ])
    report = render_markdown(table)
    rows = table.rows(numbered=True)
    assert rows[0] == ["price per kg", NOT_FOUND, "4.20 EUR [1]", NOT_FOUND]
    assert rows[1] == ["delivery", "yes / same day [2]", NOT_FOUND, NOT_FOUND]       # a pipe never breaks the table
    assert table.coverage() == {"Bakery Rossi": 1, "Forno Bianchi": 1, "Pane & Co": 0}
    assert "### Claims left out (no source)\n\n- Pane & Co / delivery: free delivery" in report
    assert f"1. {LINK}\n2. listino.pdf" in report and "No sourced data for Pane & Co" in report


def test_the_callers_cell_wins_over_a_computed_fact():
    table = competitive_table(cells=[{"entity": "CarlEgid", "feature": LOOP_FEATURE, "value": "see the docs",
                                      "source": "docs/ARCHITECTURE.md"}])
    assert table.rows()[0][1] == "see the docs" and table.features == [LOOP_FEATURE, DOMAIN_FEATURE]
    assert competitive_table("Shop", ["Other"], ["price"]).features == ["price"]          # no facts for others


@pytest.mark.parametrize("arguments, message", [
    (("", ["A"], ["f"], []), "subject: missing"),
    (("S", [], ["f"], []), "competitors: a non-empty list"),
    (("S", "A", ["f"], []), "competitors: a non-empty list"),
    (("S", ["A", "a"], ["f"], []), "a name is repeated"),
    (("S", ["S"], ["f"], []), "subject is listed among its competitors"),
    (("S", ["A"], [], []), "features: a non-empty list"),
    (("S", ["A"], ["f"], "x"), "cells: a list"),
    (("S", ["A"], ["f"], [{"entity": "B", "feature": "f", "value": "1", "source": LINK}]), "neither the subject"),
    (("S", ["A"], ["f"], [{"entity": "A", "feature": "g", "value": "1", "source": LINK}]), "not in features"),
    (("S", ["A"], ["f"], [{"entity": "A", "feature": "f", "value": " ", "source": LINK}]), "value: missing"),
    (("S", ["A"], ["f"], [{"entity": "A", "feature": "f", "value": "1", "source": "ftp://x/y"}]), "http(s)"),
    (("S", ["A"], ["f"], [{"entity": "A", "feature": "f", "value": "1", "source": LINK}] * 2), "given twice"),
])
def test_invalid_input_raises_a_clear_error(arguments, message):
    with pytest.raises(BusinessError, match=re.escape(message)):
        build_table(*arguments)


def test_tool_registered_and_writes_report_and_table(services):
    from engine.domains.framework import registry
    from engine.domains.professional.business.competitor_tool import BusinessCompetitorsTool

    agent = registry.get("business")
    assert BusinessCompetitorsTool in agent.agent_tools and "business_competitors" not in agent.auto_tools
    assert "`business_competitors`" in agent.playbook
    context, _events = _context(services)
    outputs = context.workspace / "outputs"
    outputs.mkdir(parents=True, exist_ok=True)
    (outputs / "competitors.md").write_text("mine", encoding="utf-8")
    arguments = {"subject": "Bakery Rossi", "competitors": ["Forno Bianchi"], "features": ["price per kg"],
                 "cells": [{"entity": "Forno Bianchi", "feature": "price per kg", "value": "4.20 EUR",
                            "source": LINK}]}
    result = asyncio.run(BusinessCompetitorsTool().run(arguments, context))
    assert result.ok and "### Feature Comparison Table" in result.output
    assert (outputs / "competitors.md").read_text(encoding="utf-8") == "mine"           # never over a file
    assert [f.name for f in result.files] == ["competitors_2.md", "competitors.csv"]
    with (outputs / "competitors.csv").open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.reader(handle, delimiter=";"))
    assert rows == [["Feature", "Bakery Rossi", "Forno Bianchi"], ["price per kg", NOT_FOUND, "4.20 EUR [1]"],
                    ["Sources"], ["[1]", LINK]]
    own = asyncio.run(BusinessCompetitorsTool().run({"subject": "CarlEgid", "competitors": ["LangChain"],
                                                     "include_carlegid_facts": True}, context))
    assert own.ok and "AgentLoop composed of" in own.output
    wrong = asyncio.run(BusinessCompetitorsTool().run({"subject": "S", "competitors": []}, context))
    assert not wrong.ok and "competitors: a non-empty list" in wrong.output

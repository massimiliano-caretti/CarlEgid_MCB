"""
Performance round, per-turn hot paths (results unchanged, cost lower):
  - the keyword patterns of the tool selector are compiled once and the matches of a request reused;
  - the tool fit and find_tools count the definitions' tokens incrementally (linear, not quadratic);
  - the workflow-example lookup scores every stored vector at once (numpy) and parses each vector once.
Each test compares with the previous implementation, rewritten here.
"""

from __future__ import annotations

import json
import random
import re

import pytest

from engine.agents.tool_choice import tool_fit, tool_selector, workflow_examples
from engine.tools.framework.registry import ToolRegistry

TEXTS = [
    "Manda una email a Marco con il pdf del report",
    "Fissa un appuntamento dal dentista domani alle 10",
    "Leggi il file data/survey.sav e calcola le medie",
    "Debug this crash: trace the execution of parse_date",
    "What's the weather in Rome tomorrow?",
    "Explain this Python function",
    "",
]


def old_keyword_names(text: str) -> list[str]:
    chosen: list[str] = []
    for pattern, names in tool_selector.KEYWORD_TOOLS:
        if re.search(pattern, text):
            chosen += [n for n in names if n not in chosen]
    return chosen


@pytest.mark.parametrize("text", TEXTS)
def test_keyword_matches_equal_the_old_search(text):
    lowered = text.lower()
    assert list(tool_selector.keyword_tool_names(lowered)) == old_keyword_names(lowered)
    assert tool_selector.keyword_tool_names(lowered) is tool_selector.keyword_tool_names(lowered)   # reused
    essential = tool_selector.ToolSelector._essential_tools(lowered, False)
    assert essential == set(tool_selector.core_tools()) | set(old_keyword_names(lowered))   # P2-9: the lean base
    old_requested = {name for pattern, names in tool_selector.KEYWORD_TOOLS + tool_selector.OPTIONAL_KEYWORD_TOOLS
                     if re.search(pattern, lowered) for name in names}
    assert tool_fit.requested_tools(text) == old_requested


def test_patterns_are_compiled_once():
    for pattern, _ in tool_selector.KEYWORD_TOOLS:
        assert tool_selector.compiled(pattern) is tool_selector.compiled(pattern)
    assert all(pattern in tool_selector._COMPILED for pattern, _ in tool_selector.KEYWORD_TOOLS)


def test_a_replaced_table_is_matched_again(monkeypatch):
    lowered = "send an email to marco"
    before = tool_selector.keyword_tool_names(lowered)
    monkeypatch.setattr(tool_selector.keywords, "KEYWORD_TOOLS", [(r"marco", ("contacts_find",))])
    assert tool_selector.keyword_tool_names(lowered) == ("contacts_find",) != before


def old_shrink(model, maximum, fixed, tools, keep):
    kept, dropped = list(tools), []
    for name in tool_fit.drop_order(tools, keep, {}, set()):
        kept = [tool for tool in kept if tool.name != name]
        dropped.append(name)
        if tool_fit.request_tokens(model, fixed, kept) <= maximum:
            break
    return [t.name for t in kept], dropped


@pytest.mark.parametrize("fraction", [0.25, 0.5, 0.9])
def test_shrink_keeps_exactly_the_old_tools(fraction):
    tools = ToolRegistry().all()
    needed = tool_fit.request_tokens("m", 1000, tools)
    maximum = int(needed * fraction)
    fit = tool_fit.shrink("m", maximum, 1000, tools, keep={"find_tools", "read_file", "run_python"})
    kept, dropped = old_shrink("m", maximum, 1000, tools, {"find_tools", "read_file", "run_python"})
    assert [t.name for t in fit.tools] == kept and fit.dropped == dropped
    assert fit.fitted == tool_fit.request_tokens("m", 1000, fit.tools)


def test_definitions_size_equals_the_serialised_list():
    tools = ToolRegistry().all()[:40]
    size = tool_fit.DefinitionsSize(tools)
    assert size.tokens("m") == tool_fit.definitions_tokens(tools, "m")
    size.remove(tools[3])
    size.remove(tools[10])
    rest = [t for i, t in enumerate(tools) if i not in (3, 10)]
    assert size.tokens("m") == tool_fit.definitions_tokens(rest, "m")
    assert tool_fit.DefinitionsSize([]).tokens("m") == 0


def old_make_room(current, candidates, budget, used, model):
    tools, removed, refused = list(current), [], []
    for candidate in candidates:
        trial, freed = tools + [candidate], []
        removable = [t for t in reversed(tools) if t.name not in budget.keep and t.name not in used
                     and t.name not in budget.enabled]
        while tool_fit.definitions_tokens(trial, model) > budget.tokens and removable:
            victim = removable.pop(0)
            trial = [t for t in trial if t is not victim]
            freed.append(victim)
        if tool_fit.definitions_tokens(trial, model) > budget.tokens:
            refused.append(candidate)
            continue
        tools, removed = trial, removed + freed
        budget.enabled.add(candidate.name)
    return tools, removed, refused


def test_make_room_equals_the_old_algorithm():
    tools = ToolRegistry().all()
    current, candidates = tools[:30], tools[30:36] + [tools[150]]
    for tokens in (tool_fit.definitions_tokens(current, "m"), tool_fit.definitions_tokens(current, "m") // 2):
        new = tool_fit.make_room(current, candidates, tool_fit.ToolBudget(tokens, {"read_file"}), {"write_file"}, "m")
        old = old_make_room(current, candidates, tool_fit.ToolBudget(tokens, {"read_file"}), {"write_file"}, "m")
        assert [[t.name for t in part] for part in new] == [[t.name for t in part] for part in old]


class Rows:
    def __init__(self, rows):
        self.rows = rows

    def query(self, sql, params):
        return self.rows


def test_workflow_lookup_equals_the_python_cosine():
    random.seed(7)
    vectors = [[random.uniform(-1, 1) for _ in range(64)] for _ in range(50)]
    vectors.append([0.0] * 64)                                     # zero norm: score 0
    vectors.append([1.0] * 10)                                     # another length: score 0
    query = vectors[11][:]
    scores = workflow_examples.cosines(query, vectors)
    assert scores == pytest.approx([workflow_examples.cosine(query, v) for v in vectors])
    rows = [{"id": f"r{i}", "embedding": json.dumps(v), "steps": "[\"step\"]"} for i, v in enumerate(vectors)]
    store = workflow_examples.WorkflowExampleStore.__new__(workflow_examples.WorkflowExampleStore)
    store._db = Rows(rows)
    score, row = store.best(None, "m", query, 0.5)
    assert row["id"] == "r11" and score == pytest.approx(1.0) and row["steps"] == ["step"]
    assert store.best(None, "m", [0.0] * 64, 0.5) is None
    assert store.best(None, "m", [], 0.5) is None
    assert workflow_examples.stored_vector(rows[0]) is workflow_examples.stored_vector(rows[0])   # parsed once


def test_workflow_tie_keeps_the_newest():
    rows = [{"id": "new", "embedding": "[1, 0]", "steps": "[]"}, {"id": "old", "embedding": "[2, 0]", "steps": "[]"}]
    store = workflow_examples.WorkflowExampleStore.__new__(workflow_examples.WorkflowExampleStore)
    store._db = Rows(rows)
    assert store.best(None, "m", [1, 0], 0.5)[1]["id"] == "new"

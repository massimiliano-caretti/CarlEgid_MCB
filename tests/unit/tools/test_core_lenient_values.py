"""
Values the core tools' run() clamps, maps to its default or ignores must pass the strict argument check: the schema
declares no bound or enum that would refuse a call the tool handles (the range or the fallback is in the property
description instead). Values run() really refuses stay refused.
"""

from __future__ import annotations

import pytest

from engine.tools.framework.arguments import tool_argument_check
from tests.support.registered_tools import unique_tools

LENIENT = [
    ("code_graph", {"relation": "callers", "symbol": "f", "hops": 9}),
    ("find_related", {"target": "x", "hops": 0}),
    ("git_bisect", {"good": "v1", "command": "true", "step_timeout_s": 1}),
    ("git_log", {"count": 500}),
    ("mutation_test", {"max_mutants": 500}),
    ("read_feed", {"url": "https://example.org/feed", "limit": 0}),
    ("web_search", {"query": "x", "max_results": 99, "kind": "maps"}),
    ("science_db", {"source": "arxiv", "query": "x", "max_results": 0}),
    ("sql_database", {"action": "query", "path": "data.csv", "sql": "SELECT 1", "max_rows": 0}),
    ("trace_execution", {"target": "x.py", "max_events": 1}),
    ("try_candidates", {"path": "a.py", "instructions": "x", "candidates": 9}),
    ("weather", {"place": "Rome", "days": 30, "past_days": 200, "units": "kelvin"}),
    ("math", {"operation": "differentiate", "expression": "x**2", "order": 0, "digits": 100}),
    ("math", {"operation": "solve", "expression": "x**2+1", "domain": "rational"}),
    ("create_document", {"markdown": "# T", "formats": ["rtf", "pdf"], "document_class": "memoir"}),
    ("create_spreadsheet", {"sheets": [{"name": "S", "rows": [["a", 1]], "chart": {"type": "donut"}}]}),
    ("show_data", {"kind": "chart", "chart": "donut", "series": [{"name": "s", "values": [1, 2]}]}),
    ("explore", {"question": "where?", "thoroughness": "deep"}),
    ("edit_notebook", {"action": "insert", "path": "n.ipynb", "source": "x = 1", "position": "top"}),
    ("probe_function", {"target": "f", "modes": ["fuzz"]}),
    ("deep_research", {"question": "x", "depth": "extreme"}),
    ("ocr_document", {"path": "a.pdf", "mode": "veloce"}),
    ("minimize_failure", {"input_path": "in.txt", "command": "x", "granularity": "words"}),
    ("changelog_entry", {"entry": "x", "section": "Misc"}),
    ("mouse_click", {"x": 1, "y": 2, "button": "back"}),
    ("undo_changes", {"action": "show"}),
    ("forge_ci", {"action": "checks"}),
    ("search_code", {"pattern": "x", "mode": "lines", "context_lines": 99}),
    ("python_dev", {"action": "types", "operation": "ruff"}),
    ("python_dev", {"action": "docs", "operation": "html"}),
    ("list_agents", {"kind": "everything"}),                                    # run(): others -> all
    ("ocr_document", {"path": "a.png", "mode": "slow"}),                        # run(): others -> fast
]


def _check(name: str, arguments: dict):
    tool = unique_tools()[name]
    return tool_argument_check(tool, arguments, True).violations


@pytest.mark.parametrize("name, arguments", LENIENT, ids=[f"{n}-{i}" for i, (n, _) in enumerate(LENIENT)])
def test_values_run_clamps_or_maps_to_a_default_pass(name, arguments):
    assert _check(name, arguments) == []


@pytest.mark.parametrize("name, arguments, field", [
    ("science_db", {"source": "simbad", "ra": 400, "dec": 0}, "ra"),           # run(): "ra must be in [0, 360)"
    ("code_navigation", {"action": "where"}, "action"),                          # run(): "unknown action"
    ("edit_notebook", {"action": "insert", "path": "n.ipynb", "source": "x", "cell_type": "text"}, "cell_type"),
    ("forge_pr", {"action": "merge", "method": "fast-forward"}, "method"),       # never a silent squash on a merge
    ("arena", {"action": "start", "arena_id": "a1"}, "action"),                  # run(): "unknown action"
    ("shell_session", {"action": "exec", "command": "ls"}, "action"),            # the permission dialog names the action
    ("solution_search", {"query": "x", "where": "reddit"}, "where"),            # run() has no such source
])
def test_values_run_refuses_stay_refused(name, arguments, field):
    found = _check(name, arguments)
    assert found and any(field in violation for violation in found), found


def test_brief_schemas_keep_the_catalogue_detail():
    """A flat operation tool's prompt schema has short descriptions; the operation's own schema keeps the detail."""
    from engine.tools.framework.operations import operation_schema, operation_specs

    for name, operation, field in (("refactor", "change_signature", "default"), ("browser", "press", "text"),
                                   ("canvas_document", "edit", "old_text"), ("arena", "run", "attempts"),
                                   ("python_dev", "debug", "commands"), ("shell_session", "logs", "lines"),
                                   ("math", "differentiate", "order")):
        tool = unique_tools()[name]
        brief = tool.input_schema["properties"][field]
        full = operation_schema(tool.input_schema, operation_specs(tool)[operation], "args")["properties"][field]
        assert len(full["description"]) > len(brief["description"]), (name, field)
        assert {k: v for k, v in brief.items() if k != "description"} == \
            {k: v for k, v in full.items() if k != "description"}, (name, field)       # same type, enum, default
